//! The Rust port of `src/meshpipeline/cad/face_hits.py`: the face under a click on the model (`face_at`,
//! `_closest_on_triangles`), the nearest of named faces (`answer_among`), a face's chip words and signature (`label`,
//! `plain_label`, `signature`) and its triangles for the highlight (`highlight`), on a face map given as plain lists.
//!
//! numpy's own order of operations is kept, as measured (rust/RULES.md): `einsum("ij,ij->i")` sums a row as
//! `(x0*y0 + x2*y2) + x1*y1`; `norm(v, axis=1)` as `sqrt((v0² + v1²) + v2²)`; `minimum`/`maximum` let NaN through;
//! `argmin` takes the first NaN, else the first least. Through OpenBLAS, pinned to its Haswell kernel: `norm` of the
//! click's normal is ddot, `(v0² + v1²) + v2²` with no fused step; `unit @ m` over two rows or more is dgemv_t's
//! three-column tail, `0 + fma(u2, m2, fma(u0, m0, u1*m1))`, and over one row ddot again; the part's diagonal is
//! sdot over float32, the products rounded to float32 and summed in double (the same on every kernel from Nehalem).

#![forbid(unsafe_code)]

use base64::Engine as _;
use serde_json::{Value, json};
use turn_rs::port::dicts::{items_of, marker};
use turn_rs::port::{py_str, str_or_empty};

type R<T> = Result<T, String>;

/// `PICK_TOL_SHARE`, `MAX_LABEL`, `INVALID`.
const PICK_TOL_SHARE: f64 = 0.02;
const MAX_LABEL: usize = 80;
const INVALID: &str = "invalid";

// ------------------------------------------------------------------------------------------------ the map ----

/// A face map's arrays as given (a stored map's, read by rust/face-map-read; or the recording's plain lists).
pub struct Arrays {
    pub xyz: Vec<[f32; 3]>,
    pub tris: Vec<[i64; 3]>,
    pub label: Vec<i64>,
    pub names: Vec<String>,
    pub kind: Vec<String>,
    pub radius: Vec<f64>,
    pub area: Vec<f64>,
    pub centroid: Vec<[f64; 3]>,
    pub normal: Vec<[f64; 3]>,
    pub extent: Vec<[f64; 2]>,
    pub flat: Vec<bool>,
}

/// A face map's arrays, as `_map_of` builds the FaceMap (xyz as float32), checked (`map_from`).
pub struct Map {
    xyz: Vec<[f32; 3]>,
    tris: Vec<[usize; 3]>,
    label: Vec<usize>,
    names: Vec<String>,
    kind: Vec<String>,
    radius: Vec<f64>,
    area: Vec<f64>,
    centroid: Vec<[f64; 3]>,
    normal: Vec<[f64; 3]>,
    extent: Vec<[f64; 2]>,
    flat: Vec<bool>,
}

/// `type(x) is float`: its value.
fn float_of(x: &Value) -> Option<f64> {
    match (marker(x), x) {
        (Some(("$num", Value::String(s))), _) => Some(match s.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        }),
        (None, Value::Number(n)) if n.is_f64() => n.as_f64(),
        _ => None,
    }
}

/// `type(x) is int` within int32: its value.
fn int_of(x: &Value) -> Option<i64> {
    match x {
        Value::Number(n) if !n.is_f64() => {
            n.as_i64().filter(|v| (-(1 << 31)..(1 << 31)).contains(v))
        }
        _ => None,
    }
}

/// A plain list's items (`isinstance(rows, list)`).
fn list(v: Option<&Value>) -> Option<&Vec<Value>> {
    match v {
        Some(Value::Array(a)) => Some(a),
        _ => None,
    }
}

/// A row of `width` items each read by `item`.
fn row<T: Copy + Default, const N: usize>(
    v: &Value,
    item: impl Fn(&Value) -> Option<T>,
) -> Option<[T; N]> {
    let a = v.as_array()?;
    if a.len() != N {
        return None;
    }
    let mut out = [T::default(); N];
    for (o, x) in out.iter_mut().zip(a) {
        *o = item(x)?;
    }
    Some(out)
}

/// `_map_of(face_map)`.
fn map_of(face_map: &Value) -> Option<Map> {
    let items = items_of(face_map)?;
    let get = |k: &str| {
        items
            .iter()
            .find(|(key, _)| key.as_str() == Some(k))
            .map(|(_, v)| v)
    };
    let all = |k: &str| list(get(k));
    let text = |x: &Value| x.as_str().map(str::to_owned);
    let floats = |k: &str| all(k)?.iter().map(float_of).collect::<Option<Vec<_>>>();
    let xyz: Vec<[f64; 3]> = all("xyz")?
        .iter()
        .map(|r| row(r, float_of))
        .collect::<Option<_>>()?;
    let tris: Vec<[i64; 3]> = all("tris")?
        .iter()
        .map(|r| row(r, int_of))
        .collect::<Option<_>>()?;
    let label: Vec<i64> = all("label")?.iter().map(int_of).collect::<Option<_>>()?;
    let names: Vec<String> = all("names")?.iter().map(text).collect::<Option<_>>()?;
    let kind: Vec<String> = all("kind")?.iter().map(text).collect::<Option<_>>()?;
    let radius = floats("radius_mm")?;
    let area = floats("area_m2")?;
    let centroid: Vec<[f64; 3]> = all("centroid_m")?
        .iter()
        .map(|r| row(r, float_of))
        .collect::<Option<_>>()?;
    let normal: Vec<[f64; 3]> = all("normal")?
        .iter()
        .map(|r| row(r, float_of))
        .collect::<Option<_>>()?;
    let extent: Vec<[f64; 2]> = all("extent_mm")?
        .iter()
        .map(|r| row(r, float_of))
        .collect::<Option<_>>()?;
    let flat: Vec<bool> = all("flat")?
        .iter()
        .map(Value::as_bool)
        .collect::<Option<_>>()?;
    float_of(get("scale_to_m")?)?;
    get("basis")?.as_str()?;
    #[expect(
        clippy::cast_possible_truncation,
        reason = "numpy's float64 to float32: the nearest, ties to even"
    )]
    let xyz = xyz.iter().map(|p| p.map(|v| v as f32)).collect();
    map_from(Arrays {
        xyz,
        tris,
        label,
        names,
        kind,
        radius,
        area,
        centroid,
        normal,
        extent,
        flat,
    })
}

/// The checks `_map_of` makes past the items' kinds: the per-face arrays as long as the names, each triangle's corners
/// and face in range. None for arrays that are not a face map's.
pub fn map_from(a: Arrays) -> Option<Map> {
    let Arrays {
        xyz,
        tris,
        label,
        names,
        kind,
        radius,
        area,
        centroid,
        normal,
        extent,
        flat,
    } = a;
    let f = names.len();
    if [
        kind.len(),
        radius.len(),
        area.len(),
        centroid.len(),
        normal.len(),
        extent.len(),
        flat.len(),
    ]
    .iter()
    .any(|n| *n != f)
    {
        return None;
    }
    let in_range = |v: i64, n: usize| usize::try_from(v).ok().filter(|v| *v < n);
    let label: Vec<usize> = label
        .iter()
        .map(|v| in_range(*v, f))
        .collect::<Option<_>>()?;
    if label.len() != tris.len() {
        return None;
    }
    let tris: Vec<[usize; 3]> = tris
        .iter()
        .map(|t| {
            Some([
                in_range(t[0], xyz.len())?,
                in_range(t[1], xyz.len())?,
                in_range(t[2], xyz.len())?,
            ])
        })
        .collect::<Option<_>>()?;
    Some(Map {
        xyz,
        tris,
        label,
        names,
        kind,
        radius,
        area,
        centroid,
        normal,
        extent,
        flat,
    })
}

/// `_three(v)`.
fn three(v: &Value) -> Option<[f64; 3]> {
    row(v, float_of)
}

/// `_names(v)`: the parts' own names.
fn names_ok(v: &Value) -> bool {
    items_of(v).is_some_and(|items| items.iter().all(|(k, x)| k.is_string() && x.is_string()))
}

// ---------------------------------------------------------------------------------------------- numpy ----

/// `np.minimum` / `np.maximum`: NaN wins.
fn np_min(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        f64::NAN
    } else if b < a {
        b
    } else {
        a
    }
}

fn np_max(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        f64::NAN
    } else if b > a {
        b
    } else {
        a
    }
}

fn sub(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

/// `np.einsum("ij,ij->i", x, y)` of one row.
fn einsum(x: [f64; 3], y: [f64; 3]) -> f64 {
    (x[0] * y[0] + x[2] * y[2]) + x[1] * y[1]
}

/// `np.linalg.norm(v, axis=1)` of one row (an add.reduce in order), and ddot's norm of one vector (the same order).
fn norm(v: [f64; 3]) -> f64 {
    ((v[0] * v[0] + v[1] * v[1]) + v[2] * v[2]).sqrt()
}

/// `np.argmin`: the first NaN, else the first least.
fn argmin(xs: &[f64]) -> usize {
    if let Some(i) = xs.iter().position(|x| x.is_nan()) {
        return i;
    }
    let mut best = 0;
    for (i, x) in xs.iter().enumerate() {
        if *x < xs[best] {
            best = i;
        }
    }
    best
}

fn point(m: &Map, i: usize) -> [f64; 3] {
    m.xyz[i].map(f64::from)
}

/// `FaceMap.diag_m`: `float(norm(xyz.max(axis=0) - xyz.min(axis=0)))` over float32 (sdot: float32 products summed in
/// double, the sum rounded to float32, its float32 square root).
fn diag_m(m: &Map) -> f64 {
    if m.xyz.is_empty() {
        return 0.0;
    }
    let mut lo = m.xyz[0];
    let mut hi = m.xyz[0];
    for p in &m.xyz[1..] {
        for k in 0..3 {
            let (l, h, v) = (lo[k], hi[k], p[k]);
            lo[k] = if l.is_nan() || v.is_nan() {
                f32::NAN
            } else if v < l {
                v
            } else {
                l
            };
            hi[k] = if h.is_nan() || v.is_nan() {
                f32::NAN
            } else if v > h {
                v
            } else {
                h
            };
        }
    }
    let d = [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]];
    let sum = d.iter().fold(0.0f64, |acc, x| acc + f64::from(x * x));
    #[expect(clippy::cast_possible_truncation, reason = "sdot answers a float")]
    let sq = sum as f32;
    f64::from(sq.sqrt())
}

// ------------------------------------------------------------------------------------------- face_hits ----

/// `_closest_on_triangles(p, a, b, c)` for one triangle.
fn closest(p: [f64; 3], a: [f64; 3], b: [f64; 3], c: [f64; 3]) -> [f64; 3] {
    let (ab, ac, ap) = (sub(b, a), sub(c, a), sub(p, a));
    let (d1, d2) = (einsum(ab, ap), einsum(ac, ap));
    let bp = sub(p, b);
    let (d3, d4) = (einsum(ab, bp), einsum(ac, bp));
    let cp = sub(p, c);
    let (d5, d6) = (einsum(ab, cp), einsum(ac, cp));
    let (va, vb, vc) = (d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2);
    let denom = va + vb + vc;
    let (v, w) = if denom != 0.0 {
        (vb / denom, vc / denom)
    } else {
        (0.0, 0.0)
    };
    let along =
        |o: [f64; 3], e: [f64; 3], t: f64| [o[0] + e[0] * t, o[1] + e[1] * t, o[2] + e[2] * t];
    let mut out = along(along(a, ab, v), ac, w);
    // the seven regions, last wins: edges and corners override the inside
    if va <= 0.0 && d4 - d3 >= 0.0 && d5 - d6 >= 0.0 {
        out = along(b, sub(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6)));
    }
    if vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0 {
        out = along(a, ac, d2 / (d2 - d6));
    }
    if vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0 {
        out = along(a, ab, d1 / (d1 - d3));
    }
    if d6 >= 0.0 && d5 <= d6 {
        out = c;
    }
    if d3 >= 0.0 && d4 <= d3 {
        out = b;
    }
    if d1 <= 0.0 && d2 <= 0.0 {
        out = a;
    }
    out
}

/// `face_at(fm, point_m, normal, scale=scale)`: the face index, or None.
fn face_at(m: &Map, point_m: [f64; 3], normal: Option<[f64; 3]>, scale: f64) -> Option<usize> {
    if m.tris.is_empty() {
        return None;
    }
    let p = point_m.map(|v| v / scale);
    if !p.iter().all(|v| v.is_finite()) {
        return None;
    }
    // `max(fm.diag_m, 1e-12)`: the first unless the second is greater
    let diag = diag_m(m);
    let tol = PICK_TOL_SHARE * if 1e-12 > diag { 1e-12 } else { diag };
    let corners = |t: &[usize; 3]| (point(m, t[0]), point(m, t[1]), point(m, t[2]));
    let near: Vec<usize> = (0..m.tris.len())
        .filter(|&i| {
            let (a, b, c) = corners(&m.tris[i]);
            (0..3).all(|k| {
                let lo = np_min(np_min(a[k], b[k]), c[k]) - tol;
                let hi = np_max(np_max(a[k], b[k]), c[k]) + tol;
                lo <= p[k] && p[k] <= hi
            })
        })
        .collect();
    if near.is_empty() {
        return None;
    }
    let dist: Vec<f64> = near
        .iter()
        .map(|&i| {
            let (a, b, c) = corners(&m.tris[i]);
            norm(sub(closest(p, a, b, c), p))
        })
        .collect();
    let mut score = dist.clone();
    if let Some(n) = normal {
        let nn = norm(n);
        if nn > 0.0 && nn.is_finite() {
            let unit_n = n.map(|v| v / nn);
            let weight = 0.1 * tol;
            let one_row = near.len() == 1;
            for (s, &i) in score.iter_mut().zip(&near) {
                let (a, b, c) = corners(&m.tris[i]);
                let (e1, e2) = (sub(b, a), sub(c, a));
                let cross = [
                    e1[1] * e2[2] - e1[2] * e2[1],
                    e1[2] * e2[0] - e1[0] * e2[2],
                    e1[0] * e2[1] - e1[1] * e2[0],
                ];
                let len = norm(cross);
                let len = if len.is_nan() {
                    f64::NAN
                } else if 1e-300 > len {
                    1e-300
                } else {
                    len
                };
                let u = cross.map(|v| v / len);
                // `unit @ (n / nn)`: ddot over one row, dgemv_t's three-column tail over more
                let facing = if one_row {
                    (u[0] * unit_n[0] + u[1] * unit_n[1]) + u[2] * unit_n[2]
                } else {
                    0.0 + u[2].mul_add(unit_n[2], u[0].mul_add(unit_n[0], u[1] * unit_n[1]))
                };
                *s += weight * (1.0 - facing.abs());
            }
        }
    }
    let best = argmin(&score);
    if dist[best] > tol {
        return None;
    }
    Some(m.label[near[best]])
}

/// `highlight(fm, k, scale=scale)`: (points as float32, triangles of local indices).
fn highlight(m: &Map, k: usize, scale: f64) -> (Vec<f32>, Vec<u32>) {
    let sel: Vec<&[usize; 3]> = m
        .tris
        .iter()
        .zip(&m.label)
        .filter(|(_, l)| **l == k)
        .map(|(t, _)| t)
        .collect();
    let mut used: Vec<usize> = sel.iter().flat_map(|t| t.iter().copied()).collect();
    used.sort_unstable();
    used.dedup();
    #[expect(
        clippy::cast_possible_truncation,
        reason = "astype(float32): the nearest, ties to even"
    )]
    let pts = used
        .iter()
        .flat_map(|&i| m.xyz[i].map(|v| (f64::from(v) * scale) as f32))
        .collect();
    let local = sel
        .iter()
        .flat_map(|t| {
            t.iter()
                .map(|i| u32::try_from(used.binary_search(i).unwrap_or(0)).unwrap_or(0))
        })
        .collect();
    (pts, local)
}

/// A float as the bindings carry it (NaN, the infinities and -0 as markers).
fn pf(x: f64) -> Value {
    if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x.is_infinite() {
        json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }})
    } else if x == 0.0 && x.is_sign_negative() {
        json!({"$num": "-0"})
    } else {
        json!(x)
    }
}

/// `_n(v)`.
fn n_text(v: f64) -> String {
    if v >= 100.0 {
        format!("{v:.0}")
    } else {
        measured_setup_rs::port::g(v, 3)
    }
}

/// `label(fm, k, names)`.
fn label(m: &Map, k: usize, names: Option<&Value>) -> R<String> {
    let name = &m.names[k];
    let who = match name.rfind("_Face_") {
        Some(at) => {
            let (head, tail) = (&name[..at], &name[at + "_Face_".len()..]);
            let given = names
                .and_then(items_of)
                .and_then(|items| {
                    items
                        .into_iter()
                        .find(|(key, _)| key.as_str() == Some(head))
                        .map(|(_, v)| v)
                })
                .unwrap_or(Value::Null);
            let readable = body_names_rs::port::readable(given)?;
            let part = if readable.is_empty() {
                head.replace('_', " ")
            } else {
                readable
            };
            format!("{part} face {tail}")
        }
        None => name.replace('_', " "),
    };
    let kind = m.kind[k].as_str();
    let r = m.radius[k];
    let [e1, e2] = m.extent[k];
    let size = format!("{} × {} mm", n_text(e1), n_text(e2));
    let what = if kind == "plane" || (kind.is_empty() && m.flat[k]) {
        format!("flat {size}")
    } else if kind == "cylinder" && r.is_finite() {
        format!("round Ø{} mm", n_text(2.0 * r))
    } else if kind == "sphere" && r.is_finite() {
        format!("ball Ø{} mm", n_text(2.0 * r))
    } else if kind == "cone" {
        format!("tapered {size}")
    } else if kind == "torus" && r.is_finite() {
        format!("rounded edge R{} mm", n_text(r))
    } else if r.is_finite() {
        format!("curved R{} mm", n_text(r))
    } else {
        format!("curved {size}")
    };
    Ok(format!("{who} · {what}").chars().take(MAX_LABEL).collect())
}

/// `signature(fm, k, scale=scale)`.
fn signature(m: &Map, k: usize, scale: f64) -> Value {
    json!({
        "area_m2": pf(m.area[k] * scale * scale),
        "centroid_m": m.centroid[k].iter().map(|v| pf(v * scale)).collect::<Vec<_>>(),
        "normal": m.normal[k].iter().map(|v| pf(*v)).collect::<Vec<_>>(),
    })
}

/// `plain_label(text)`.
fn plain_label(text: &str) -> String {
    let Some((_, what)) = text.split_once(" · ") else {
        return text.to_owned();
    };
    let (word, mut rest) = what.split_once(' ').unwrap_or((what, ""));
    let stripped;
    if word == "rounded" && rest.starts_with("edge") {
        stripped = py_strip(&rest[4..]).to_owned();
        rest = &stripped;
    }
    let kind = match word {
        "flat" => "flat face",
        "round" => "round face",
        "ball" => "ball-shaped face",
        "tapered" => "tapered face",
        "rounded" => "rounded edge",
        "curved" => "curved face",
        _ => return text.to_owned(),
    };
    if rest.is_empty() {
        format!("the {kind}")
    } else {
        format!("the {kind}, {rest}")
    }
}

/// `str.strip()`: Python's whitespace (`char::is_whitespace` and U+001C..U+001F).
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// The route's answer for face `k`: id, chip words, signature and highlight (`answer_at`, `answer_among`).
fn answer(m: &Map, k: usize, scale: f64, names: Option<&Value>) -> R<Value> {
    let (pts, tris) = highlight(m, k, scale);
    let engine = base64::engine::general_purpose::STANDARD;
    let points: Vec<u8> = pts.iter().flat_map(|v| v.to_le_bytes()).collect();
    let corners: Vec<u8> = tris.iter().flat_map(|v| v.to_le_bytes()).collect();
    Ok(json!({
        "id": m.names[k],
        "label": label(m, k, names)?,
        "sig": signature(m, k, scale),
        "highlight": {"points_b64": engine.encode(points), "tris_b64": engine.encode(corners), "units": "m"},
    }))
}

/// `answer_at(fm, scale, point_m, normal, names_of)` on a checked map: the route's answer (`{"id": null}` off the part).
/// `part_names` is asked only for a part's face.
pub fn face_at_on(
    m: &Map,
    scale: f64,
    point_m: [f64; 3],
    normal: Option<[f64; 3]>,
    part_names: impl FnOnce() -> Value,
) -> R<Value> {
    let Some(k) = face_at(m, point_m, normal, scale) else {
        return Ok(json!({"id": null}));
    };
    let names = if m.names[k].contains("_Face_") {
        part_names()
    } else {
        json!({})
    };
    answer(m, k, scale, Some(&names))
}

/// `answer_among(fm, scale, point_m, names)` on a checked map.
pub fn face_among_on(m: &Map, scale: f64, point_m: [f64; 3], wanted: &[Value]) -> R<Value> {
    let mut ks = Vec::new();
    for n in wanted {
        let n = py_str(n)?;
        if let Some(k) = m.names.iter().position(|x| *x == n) {
            ks.push(k);
        }
    }
    let p = point_m.map(|v| v / scale);
    if ks.is_empty() || !p.iter().all(|v| v.is_finite()) {
        return Ok(json!({"id": null}));
    }
    let (mut best, mut best_d) = (None, f64::INFINITY);
    for k in ks {
        let mut d: Option<f64> = None;
        for (t, _) in m.tris.iter().zip(&m.label).filter(|(_, l)| **l == k) {
            let q = closest(p, point(m, t[0]), point(m, t[1]), point(m, t[2]));
            let e = norm(sub(q, p));
            // `np.min`: NaN wins
            d = Some(match d {
                None => e,
                Some(x) => np_min(x, e),
            });
        }
        if let Some(d) = d
            && d < best_d
        {
            (best, best_d) = (Some(k), d);
        }
    }
    match best {
        None => Ok(json!({"id": null})),
        Some(k) => answer(m, k, scale, None),
    }
}

/// `_map_of(face_map)`: the checked map of arrays given as plain lists, or None.
pub fn map_value(face_map: &Value) -> Option<Map> {
    map_of(face_map)
}

/// The map's face names (`fm.names`).
pub fn names(m: &Map) -> &[String] {
    &m.names
}

/// `float(max(fm.extent_mm[k]))`: the first size unless the second is greater.
pub fn extent_max(m: &Map, k: usize) -> f64 {
    let [e1, e2] = m.extent[k];
    if e2 > e1 { e2 } else { e1 }
}

/// `face_map.label(fm, k, names)` (`names`: the parts' own names, or None).
pub fn label_on(m: &Map, k: usize, names: Option<&Value>) -> R<String> {
    label(m, k, names)
}

/// `face_map.signature(fm, k, scale=scale)`.
pub fn signature_on(m: &Map, k: usize, scale: f64) -> Value {
    signature(m, k, scale)
}

/// `face_map.face_at(fm, point_m, normal, scale=scale)`: the face index, or None.
pub fn face_at_k(
    m: &Map,
    point_m: [f64; 3],
    normal: Option<[f64; 3]>,
    scale: f64,
) -> Option<usize> {
    face_at(m, point_m, normal, scale)
}

/// `change_request._near_faces(fm, p, r)`: (face, its nearest distance to p) for every face within r of p, in the order
/// the faces first come up among the triangles (the dict's insertion order).
pub fn near_faces(m: &Map, q: [f64; 3], r: f64) -> Vec<(usize, f64)> {
    let mut out: Vec<(usize, f64)> = Vec::new();
    if r <= 0.0 || m.tris.is_empty() {
        return out;
    }
    for (t, &k) in m.tris.iter().zip(&m.label) {
        let (a, b, c) = (point(m, t[0]), point(m, t[1]), point(m, t[2]));
        let inside = (0..3).all(|i| {
            let lo = np_min(np_min(a[i], b[i]), c[i]) - r;
            let hi = np_max(np_max(a[i], b[i]), c[i]) + r;
            lo <= q[i] && q[i] <= hi
        });
        if !inside {
            continue;
        }
        let d = norm(sub(closest(q, a, b, c), q));
        if d <= r {
            // `min(out.get(k, inf), d)`: the kept distance unless the new one is less
            match out.iter_mut().find(|(f, _)| *f == k) {
                Some((_, kept)) => {
                    if d < *kept {
                        *kept = d;
                    }
                }
                None => out.push((k, d)),
            }
        }
    }
    out
}

/// `plain_label(text)` of a text.
pub fn plain(text: &str) -> String {
    plain_label(text)
}

/// Port of `face_at_data` (`src/meshpipeline/cad/face_hits.py:274`).
pub fn face_at_data(
    face_map: serde_json::Value,
    scale: f64,
    point_m: serde_json::Value,
    normal: serde_json::Value,
    part_names: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let (Some(m), Some(p)) = (map_of(&face_map), three(&point_m)) else {
        return Ok(json!(INVALID));
    };
    let normal = match normal {
        Value::Null => None,
        n => match three(&n) {
            Some(n) => Some(n),
            None => return Ok(json!(INVALID)),
        },
    };
    if !names_ok(&part_names) {
        return Ok(json!(INVALID));
    }
    face_at_on(&m, scale, p, normal, || part_names.clone())
}

/// Port of `face_among_data` (`src/meshpipeline/cad/face_hits.py:284`).
pub fn face_among_data(
    face_map: serde_json::Value,
    scale: f64,
    point_m: serde_json::Value,
    names: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let (Some(m), Some(point_m), Value::Array(wanted)) =
        (map_of(&face_map), three(&point_m), &names)
    else {
        return Ok(json!(INVALID));
    };
    face_among_on(&m, scale, point_m, wanted)
}

/// Port of `label_data` (`src/meshpipeline/cad/face_hits.py:293`).
pub fn label_data(
    face_map: serde_json::Value,
    k: i64,
    names: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let Some(m) = map_of(&face_map) else {
        return Ok(json!(INVALID));
    };
    let Some(k) = usize::try_from(k).ok().filter(|k| *k < m.names.len()) else {
        return Ok(json!(INVALID));
    };
    if !(names.is_null() || names_ok(&names)) {
        return Ok(json!(INVALID));
    }
    Ok(json!(label(&m, k, Some(&names))?))
}

/// Port of `signature_data` (`src/meshpipeline/cad/face_hits.py:302`).
pub fn signature_data(
    face_map: serde_json::Value,
    k: i64,
    scale: f64,
) -> Result<serde_json::Value, String> {
    let Some(m) = map_of(&face_map) else {
        return Ok(json!(INVALID));
    };
    let Some(k) = usize::try_from(k).ok().filter(|k| *k < m.names.len()) else {
        return Ok(json!(INVALID));
    };
    Ok(signature(&m, k, scale))
}

/// Port of `plain_data` (`src/meshpipeline/cad/face_hits.py:310`).
pub fn plain_data(text: serde_json::Value) -> Result<String, String> {
    Ok(plain_label(&str_or_empty(&text)?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numpy_orders() {
        assert_eq!(einsum([1.0, 2.0, 3.0], [4.0, 5.0, 6.0]), 32.0);
        assert_eq!(argmin(&[3.0, 1.0, 1.0]), 1);
        assert_eq!(argmin(&[3.0, f64::NAN, 1.0]), 1);
        assert!(np_min(1.0, f64::NAN).is_nan());
        assert_eq!(n_text(99.96), "100");
        assert_eq!(
            plain_label("Face 3 · rounded edge R2 mm"),
            "the rounded edge, R2 mm"
        );
    }

    #[test]
    fn corners_and_inside() {
        let (a, b, c) = ([0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]);
        assert_eq!(closest([-1.0, -1.0, 0.0], a, b, c), a);
        assert_eq!(closest([2.0, -0.5, 0.0], a, b, c), b);
        assert_eq!(closest([0.25, 0.25, 1.0], a, b, c), [0.25, 0.25, 0.0]);
    }
}
