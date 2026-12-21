//! The Rust port of `src/meshpipeline/render/vtk_export.py`: the delivered boundary and its
//! per-face quality fields as a legacy VTK PolyData file, byte for byte as the original packs it.
//!
//! The surface arrives as a Python value in the recording encoding (plain JSON plus the `$num` and
//! `$int` number markers). numpy's part (decode base64, read little-endian 32-bit words, write
//! them big-endian) is done on bytes here, and every error the original raises on a malformed
//! payload keeps its class and message.

#![forbid(unsafe_code)]

use std::sync::LazyLock;

use serde_json::{Map, Value};
use unicode_general_category::{GeneralCategory as G, get_general_category};

type R<T> = Result<T, String>;
type Words = Vec<[u8; 4]>;
/// A patch to draw, with its points and polygon records when they are decoded already.
type Patch<'a> = (&'a Value, Option<(Words, Words)>);

static NULL: Value = Value::Null;
static EMPTY: LazyLock<Value> = LazyLock::new(|| Value::Object(Map::new()));

/// The per-face fields the viewer colours by, in the order they are written.
const FIELDS: [&str; 3] = ["non_ortho", "skewness", "aspect_ratio"];

/// The legacy header's title line is limited to 256 characters.
const TITLE_MAX: usize = 255;

/// A number the recording writes as a one-key marker: `$num` (NaN, ±Infinity, -0) or `$int`.
fn marker(v: &Value) -> Option<(&str, &str)> {
    let (k, x) = v.as_object().filter(|o| o.len() == 1)?.iter().next()?;
    matches!(k.as_str(), "$num" | "$int").then_some((k.as_str(), x.as_str()?))
}

/// The dict a value is, if it is one.
fn dict(v: &Value) -> Option<&Map<String, Value>> {
    v.as_object().filter(|_| marker(v).is_none())
}

/// `float(v)` for an int or a float (a bool is an int).
fn number(v: &Value) -> Option<f64> {
    match (v, marker(v)) {
        (Value::Bool(b), _) => Some(f64::from(u8::from(*b))),
        (Value::Number(n), _) => n.as_f64(),
        (_, Some((_, x))) => x.replace("Infinity", "inf").parse().ok(),
        _ => None,
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> &'static str {
    match (v, marker(v)) {
        (_, Some(("$num", _))) => "float",
        (_, Some(_)) => "int",
        (Value::Null, _) => "NoneType",
        (Value::Bool(_), _) => "bool",
        (Value::Number(n), _) if n.is_f64() => "float",
        (Value::Number(_), _) => "int",
        (Value::String(_), _) => "str",
        (Value::Array(_), _) => "list",
        (Value::Object(_), _) => "dict",
    }
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        _ => dict(v).map_or(number(v) != Some(0.0), |o| !o.is_empty()),
    }
}

/// `v.get(k)`: `AttributeError` when `v` is not a dict.
fn get<'a>(v: &'a Value, k: &str) -> R<&'a Value> {
    let name = type_name(v);
    let err = || format!("AttributeError: '{name}' object has no attribute 'get'");
    Ok(dict(v).ok_or_else(err)?.get(k).unwrap_or(&NULL))
}

/// `v.get(k) or {}`.
fn get_or_empty<'a>(v: &'a Value, k: &str) -> R<&'a Value> {
    let x = get(v, k)?;
    Ok(if truthy(x) { x } else { &EMPTY })
}

/// Rust's `1.5e-7` written as Python writes it: `1.5e-07`.
fn exp_form(s: &str) -> String {
    let (m, e) = s.split_once('e').unwrap_or((s, "0"));
    let e: i32 = e.parse().unwrap_or(0);
    format!("{m}e{}{:02}", if e < 0 { '-' } else { '+' }, e.abs())
}

/// `repr(x)` for a float: shortest round-trip digits, fixed for an exponent in -4..16.
fn repr_float(x: f64) -> String {
    match x {
        _ if x.is_nan() => "nan".into(),
        _ if x.is_infinite() => (if x > 0.0 { "inf" } else { "-inf" }).into(),
        _ if x == 0.0 || (1e-4..1e16).contains(&x.abs()) => {
            // a tie between two shortest spellings rounds to even, as Python's does
            let d = format!("{x}").split_once('.').map_or(0, |(_, t)| t.len());
            let s = format!("{x:.d$}");
            if s.contains('.') { s } else { s + ".0" }
        }
        _ => exp_form(&format!("{x:e}")),
    }
}

/// `format(x, 'g')`: six significant digits, trailing zeros dropped.
fn format_g(x: f64) -> String {
    let trim = |s: &str| match s.contains('.') {
        true => s.trim_end_matches('0').trim_end_matches('.').to_string(),
        false => s.to_string(),
    };
    let sci = format!("{x:.5e}");
    let (m, e) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = e.parse().unwrap_or(0);
    match x {
        _ if !x.is_finite() => repr_float(x),
        _ if (-4..6).contains(&exp) => trim(&format!("{x:.*}", (5 - exp) as usize)),
        _ => exp_form(&format!("{}e{exp}", trim(m))),
    }
}

/// The categories `str.isprintable` refuses (space aside).
const HIDDEN: [G; 8] = [
    G::Control,
    G::Format,
    G::Surrogate,
    G::PrivateUse,
    G::Unassigned,
    G::LineSeparator,
    G::ParagraphSeparator,
    G::SpaceSeparator,
];

/// `repr(s)` for a `str`.
fn repr_str(s: &str) -> String {
    let q = ['\'', '"'][usize::from(s.contains('\'') && !s.contains('"'))];
    let mut o = String::from(q);
    for c in s.chars() {
        let n = c as u32;
        let shown = c.is_ascii_graphic() || c == ' ';
        let printable = shown || !c.is_ascii() && !HIDDEN.contains(&get_general_category(c));
        match c {
            '\\' | '\'' | '"' if c == q || c == '\\' => o.extend(['\\', c]),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            _ if printable => o.push(c),
            _ if n < 0x100 => o.push_str(&format!("\\x{n:02x}")),
            _ if n < 0x10000 => o.push_str(&format!("\\u{n:04x}")),
            _ => o.push_str(&format!("\\U{n:08x}")),
        }
    }
    o.push(q);
    o
}

/// `repr(v)`.
fn repr(v: &Value) -> String {
    let join = |items: Vec<String>| items.join(", ");
    match (v, marker(v)) {
        (_, Some(("$int", x))) => x.into(),
        (_, Some(_)) => repr_float(number(v).unwrap_or(-0.0)),
        (Value::Null, _) => "None".into(),
        (Value::Bool(b), _) => (if *b { "True" } else { "False" }).into(),
        (Value::Number(n), _) if n.is_f64() => repr_float(n.as_f64().unwrap_or(f64::NAN)),
        (Value::Number(n), _) => n.to_string(),
        (Value::String(s), _) => repr_str(s),
        (Value::Array(a), _) => format!("[{}]", join(a.iter().map(repr).collect())),
        (Value::Object(o), _) => {
            let kv = |(k, v): (&String, &Value)| format!("{}: {}", repr_str(k), repr(v));
            format!("{{{}}}", join(o.iter().map(kv).collect()))
        }
    }
}

/// `str(v)`.
fn to_str(v: &Value) -> String {
    v.as_str().map_or_else(|| repr(v), str::to_string)
}

/// `base64.b64decode(v)`: CPython's non-strict decoder, which skips characters outside the
/// alphabet and stops at a complete pad.
fn b64decode(v: &Value) -> R<Vec<u8>> {
    let name = type_name(v);
    let text = match v.as_str() {
        Some(s) if s.is_ascii() => s.as_bytes(),
        Some(_) => Err("ValueError: string argument should contain only ASCII characters")?,
        None => Err(format!(
            "TypeError: argument should be a bytes-like object or ASCII string, not '{name}'"
        ))?,
    };
    const ALPHABET: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let (mut out, mut quad, mut acc, mut pads) = (Vec::new(), 0, 0u32, 0);
    for &c in text {
        if c == b'=' {
            pads += u8::from(quad >= 2);
            if quad >= 2 && quad + pads >= 4 {
                return Ok(out);
            }
        } else if let Some(ch) = ALPHABET.iter().position(|a| *a == c) {
            (acc, pads, quad) = ((acc << 6) | ch as u32, 0, quad + 1);
            if quad > 1 {
                out.push((acc >> (8 - 2 * quad)) as u8);
            }
            quad %= 4;
        }
    }
    match quad {
        0 => Ok(out),
        1 => Err(format!(
            "binascii.Error: Invalid base64-encoded string: number of data characters ({}) \
             cannot be 1 more than a multiple of 4",
            out.len() / 3 * 4 + 1
        )),
        _ => Err("binascii.Error: Incorrect padding".into()),
    }
}

/// `np.frombuffer(base64.b64decode(v), <4-byte dtype>)`, as its little-endian words.
pub fn words(v: &Value) -> R<Words> {
    let b = b64decode(v)?;
    match b.as_chunks::<4>() {
        (w, []) => Ok(w.to_vec()),
        _ => Err("ValueError: buffer size must be a multiple of element size".into()),
    }
}

/// Words written big-endian, as `astype(">f4")` writes them.
fn be(ws: &[[u8; 4]]) -> impl Iterator<Item = u8> + '_ {
    ws.iter().flat_map(|w| [w[3], w[2], w[1], w[0]])
}

/// `_as_polygons`: a drawn patch with its points and polygon records, decoded already for a
/// triangle patch (one triangle record per three corners) and left to the main loop for a
/// polyMesh patch. `None` for a patch with nothing to draw.
fn as_polygons(p: &Value) -> R<Option<Patch<'_>>> {
    if truthy(get(p, "points_b64")?) && truthy(get(p, "polys_b64")?) {
        return Ok(Some((p, None)));
    }
    let raw = get(p, "positions_b64")?;
    if !truthy(raw) {
        return Ok(None);
    }
    let pos = words(raw)?;
    if pos.is_empty() || !pos.len().is_multiple_of(9) {
        return Ok(None);
    }
    let recs = (0..pos.len() as u32 / 9).flat_map(|t| [3, 3 * t, 3 * t + 1, 3 * t + 2]);
    Ok(Some((p, Some((pos, recs.map(u32::to_le_bytes).collect())))))
}

/// Port of `surface_to_vtk` (`src/meshpipeline/render/vtk_export.py:42`).
pub fn surface_to_vtk(surface: serde_json::Value) -> Result<Vec<u8>, String> {
    let listed = get_or_empty(&surface, "patches")?;
    let items: &[Value] = match listed {
        Value::Array(a) => a,
        Value::String(_) => &[],
        _ if dict(listed).is_some() => &[],
        _ => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(listed)
        ))?,
    };
    let mut patches = Vec::new();
    for p in items.iter().filter(|p| dict(p).is_some()) {
        patches.extend(as_polygons(p)?);
    }
    if patches.is_empty() {
        return Err("ValueError: the surface carries no mesh patches to export".into());
    }
    let qf = get_or_empty(&surface, "quality_fields")?;
    let (qpatches, metrics) = (get_or_empty(qf, "patches")?, get_or_empty(qf, "metrics")?);

    let (mut pts_out, mut polys_out, mut pids) = (Vec::new(), Vec::new(), Vec::new());
    let mut fields: [Vec<u8>; 3] = Default::default();
    let mut have = [false; 3];
    let (mut n_points, mut n_polys, mut total) = (0i64, 0, 0);
    for (i, (p, decoded)) in patches.iter().enumerate() {
        let name = get(p, "name")?;
        let pts = match decoded {
            Some((pts, _)) => pts.clone(),
            None => words(get(p, "points_b64")?)?,
        };
        if !pts.len().is_multiple_of(3) {
            let n = pts.len();
            return Err(format!(
                "ValueError: cannot reshape array of size {n} into shape (3)"
            ));
        }
        let polys = match decoded {
            Some((_, polys)) => polys.clone(),
            None => words(get(p, "polys_b64")?)?,
        };
        let polys: Vec<u32> = polys.into_iter().map(u32::from_le_bytes).collect();
        // records are [n, v0 .. vn-1]; walk them to find the size slots, then move every vertex
        // id up by the points already written
        let mut is_size = vec![false; polys.len()];
        let mut k = 0;
        while k < polys.len() {
            is_size[k] = true;
            k += polys[k] as usize + 1;
        }
        if k != polys.len() {
            let name = repr(name);
            return Err(format!(
                "ValueError: patch {name}: polygon stream is inconsistent"
            ));
        }
        let n_here = is_size.iter().filter(|s| **s).count();
        pts_out.extend(be(&pts));
        for (v, size) in polys.iter().zip(&is_size) {
            let shifted = i64::from(*v) + if *size { 0 } else { n_points };
            polys_out.extend((shifted as i32).to_be_bytes());
        }
        pids.extend((0..n_here).flat_map(|_| (i as i32).to_be_bytes()));
        get(qpatches, "")?;
        let q = match name {
            Value::Array(_) => return Err("TypeError: unhashable type: 'list'".into()),
            _ if dict(name).is_some() => return Err("TypeError: unhashable type: 'dict'".into()),
            Value::String(s) => qpatches.get(s).unwrap_or(&NULL),
            _ => &NULL,
        };
        let q = if truthy(q) { q } else { &EMPTY };
        for (j, f) in FIELDS.iter().enumerate() {
            let raw = get(q, &format!("{f}_b64"))?;
            match if truthy(raw) { Some(words(raw)?) } else { None } {
                Some(a) if a.len() == n_here => {
                    fields[j].extend(be(&a));
                    have[j] = true;
                }
                _ => fields[j].extend((0..n_here).flat_map(|_| f32::NAN.to_be_bytes())),
            }
        }
        n_points += (pts.len() / 3) as i64;
        n_polys += n_here;
        total += polys.len();
    }

    let mut names = Vec::new();
    for (i, (p, _)) in patches.iter().enumerate() {
        names.push(format!("{i}={}", to_str(get(p, "name")?)));
    }
    let mut title = format!("hexera mesh quality - patches: {}", names.join(" "));
    let mut lims = Vec::new();
    for (f, _) in FIELDS.iter().zip(have).filter(|(_, h)| *h) {
        let limit = get(get_or_empty(metrics, f)?, "limit")?;
        match number(limit) {
            // `format(int, 'g')` converts the int to a float first
            Some(x) if x.is_infinite() && marker(limit).is_some_and(|m| m.0 == "$int") => {
                Err("OverflowError: int too large to convert to float")?
            }
            Some(x) => lims.push(format!("{f}<={}", format_g(x))),
            None => {}
        }
    }
    if !lims.is_empty() {
        title += &format!(" - bars: {}", lims.join(" "));
    }
    let ascii = |c: char| if c.is_ascii() { c as u8 } else { b'?' };

    let mut out = b"# vtk DataFile Version 3.0\n".to_vec();
    out.extend(title.chars().map(ascii).take(TITLE_MAX));
    out.extend(format!("\nBINARY\nDATASET POLYDATA\nPOINTS {n_points} float\n").bytes());
    out.extend(pts_out);
    out.extend(format!("\nPOLYGONS {n_polys} {total}\n").bytes());
    out.extend(polys_out);
    out.extend(format!("\nCELL_DATA {n_polys}\n").bytes());
    out.extend(b"SCALARS patch_id int 1\nLOOKUP_TABLE default\n");
    out.extend(pids);
    out.push(b'\n');
    for (j, f) in FIELDS.iter().enumerate().filter(|(j, _)| have[*j]) {
        out.extend(format!("SCALARS {f} float 1\nLOOKUP_TABLE default\n").bytes());
        out.extend(&fields[j]);
        out.push(b'\n');
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn decodes_and_formats_like_python() {
        assert_eq!(b64decode(&json!("ab==cd")).unwrap(), b"i");
        assert_eq!(b64decode(&json!("  ab cd ")).unwrap(), b"i\xb7\x1d");
        assert_eq!(
            b64decode(&json!("ab=c")),
            Err("binascii.Error: Incorrect padding".into())
        );
        assert_eq!(format_g(1e20), "1e+20");
        assert_eq!(format_g(123456789.0), "1.23457e+08");
        assert_eq!(format_g(100000.5), "100000");
        assert_eq!(repr_float(1e22), "1e+22");
        assert_eq!(repr_float(100.0), "100.0");
        assert_eq!(
            repr(&json!(["'", {"k": "\u{2028}"}])),
            "[\"'\", {'k': '\\u2028'}]"
        );
    }
}
