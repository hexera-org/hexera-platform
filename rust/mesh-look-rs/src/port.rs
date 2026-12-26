//! The Rust port of `src/meshpipeline/application/mesh_look.py`: what the delivered mesh is at a place (CHAT-llm13) -
//! the place index a viewer payload carries, and one lookup on it as the chat model asks it (look_up_mesh): the faces
//! picked, a point, a kind of place, the worst faces by a measure, or the overview. Python's values throughout: `<`
//! between mixed types raises as Python's does, `sorted` on fewer than 64 keys is CPython 3.12's binary insertion,
//! `sum` of floats its Neumaier sum (py-floats-rs) and `math.dist` its `vector_norm` (float-dist-rs).

#![forbid(unsafe_code)]

use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::carry::{call, out_err, relone, unlone};
use turn_rs::port::dicts::{dict_value, items_of, iterate, marker, py_dict, py_type};
use turn_rs::port::{at, equal, is_mapping, number, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// A dict literal (`{"key": value, ...}`), keys in the order written.
macro_rules! d {
    ($($k:literal => $v:expr),* $(,)?) => { dict_value(vec![$((s($k), $v)),*]) };
}
/// A dict's items in order (keys as values).
type D = Vec<(Value, Value)>;

/// plan_look.OVERVIEW_N, MAX_PICKS; POLY_KINDS; SIG_REACH.
const OVERVIEW_N: i64 = 3;
const MAX_PICKS: usize = 12;
const POLY_KINDS: [&str; 3] = ["shell", "brick", "polymesh"];
const SIG_REACH: f64 = 0.05;
const NOT_HELD: &str = "the delivered mesh's place index holds no numbers for this pick";
const BUILT_NOTE: &str = "measured on the delivered mesh at the faces the user picked - these are the numbers for that place; a number said for it must be one of these";
const MATCHED: &str = "the delivered mesh groups its surface by region, not by CAD face: this is the region where the picked face is (matched by its centre and area)";
const WALL_NOT_PLACED: &str = "place not held: no wall in this index carries this figure - say the figure and say plainly that where that wall is is not known here (\"place not held\"); never name a face or a place for it";
const WALL_HELD_BUILT_NOTE: &str = "the user typed this size and it was HELD on the thin walls as they asked (their size, not the rules' size): fewer than 2 elements through them is what their size gives, not a target this run missed. Say their size was held and the measured count it gives there; never call 2 a target, the aim or a miss. planned_through_wall is the plan's figure at the plan's thinnest spot - say it only as planned.";
const NO_INDEX: &str = "this delivered mesh carries no place-by-place numbers (its run came before them, its index could not be built, or its kind is not indexed yet): only the whole-mesh figures are held - say so, and give the nearest figure held";
const OVERVIEW_IS: &str = "measured on the delivered mesh, place by place (no face was picked): the thinnest walls and the worst faces; a pick gives any face's own numbers";
const POINT_IS: &str = "measured on the delivered mesh at that point: the faces there (each face's own numbers, not the point's alone)";
const NOTHING_NEAR: &str = "no face of the delivered mesh comes within that distance of the point";
/// MEANS, a key and its words on each line.
const MEANS: &str = "\
edge_mm\telement edge lengths on that face's surface: [smallest, median, largest] in mm - the median is the element size there, as the FEA checks measure a face\n\
behind_mm\tedge lengths of the volume elements right behind that face: [smallest, median, largest] in mm\n\
tris\tsurface elements on that face\n\
behind\tvolume elements touching that face\n\
quality\teach quality measure over the elements at that face: worst and typical (median), the limit the result holds it to, low=true when smaller is worse, past_limit = how many elements there are past it (a CFD wall region: the cell behind each wall face; boundary_limit = checkMesh's own skewness bar on the boundary, beside the engine's limit inside)\n\
measured_size_mm\tthe element size there AS BUILT (the median surface edge, measured on the delivered mesh) - the size to say for the place\n\
planned\twhat the plan aimed for on that face BEFORE the run and by which rule (planned_size_mm, rule, why) - a target, not the delivered size; say it as planned only beside the measured size\n\
through_wall\telements through the wall under that face, the checks' own count (the wall's thickness over the median size of the wall's faces together, wall_faces)\n\
per_quarter_turn\telements per quarter turn round that hole, fillet or notch (radius_mm), the checks' own count (a quarter turn of the radius over the measured size); elements_around = a full turn by the same rule\n\
rim_edges\telement edges counted round each rim of that hole, fillet or notch on the delivered mesh\n\
walls\teach wall the plan measured: its faces together (the wall lies between them), thickness, measured size, elements through it (the checks' count), and where\n\
walls_short\tthe result's own through-the-wall rows on that face that fell short of their count\n\
bands\tbands of the face where its wall thins towards an edge (edge_with, from_edge_mm): thickness, the element size there and the elements through it\n\
thin_spots\tthin spots of the wall under that face: where (at_mm), how thick, the element size there and the elements through it\n\
next_to\tthe faces sharing an edge with it and their median element size in mm\n\
centre_mm\twhere the face is (area-weighted middle, mm in the delivered mesh's frame)\n\
elements\telements of the drawn surface in that region (quads and trias: plate elements on a shell, hexahedron faces on a solid of hexahedra)\n\
bricks\tthe result's own hexahedron rows for the hexahedra carrying that region's faces: per measure the worst, the limit and its direction (op), past_limit = hexahedra past it (bricks_measured: how many)\n\
thickness_mm\tthe shell's plate thickness on that mid-face (the midsurface's own measure)\n\
matched\ta pick on a shell or hex mesh: the region where the picked face is\n\
face_width_mm\ta CFD wall region: the surface faces' width there (square root of each face's area), [smallest, median, largest] in mm - the median is the surface cell size there\n\
first_cell_mm\ta CFD wall region: the height of the wall's first cell, layer or not, [p10, median, p90] in mm over its faces (measured on the delivered mesh)\n\
first_layer_mm\ta CFD wall region: the first layer's height where the wall has a layer (area median, mm)\n\
layers\ta CFD wall region: the layers counted on the delivered mesh there - asked (the run's count), mean_found, the share of the area with all asked (area_with_all_asked) and with any (area_with_any), and area_by_count {layers: share of the area}\n\
y_plus\ta CFD wall region: y+ at the first cell from the run's own viscous length - the share of the area resolved / buffer / band / over and the median; there is none when the run recorded no viscous length\n\
wall_faces\ta CFD wall region: the mesh's wall faces in it\n\
patch\tthe wall patch the region is on";

// ------------------------------------------------------------------------------------------------ Python's values

/// An export's answer: its arguments' lone surrogates carried, its value and error handed back as Python's.
fn go(f: impl FnOnce() -> R<Value>) -> R<Value> {
    let _call = call();
    f().map(relone).map_err(out_err)
}

fn s(x: &str) -> Value {
    json!(x)
}

/// `f(x)` for each item, the first error raised.
fn all<T, U>(xs: impl IntoIterator<Item = T>, f: impl FnMut(T) -> R<U>) -> R<Vec<U>> {
    xs.into_iter().map(f).collect()
}

/// `d[key] = v` (in place when the key is there).
fn put(d: &mut D, key: &str, v: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = v,
        None => d.push((s(key), v)),
    }
}

/// `d.get(key)` on items.
fn item(d: &D, key: &str) -> Value {
    let found = d.iter().find(|(k, _)| k.as_str() == Some(key));
    found.map(|(_, v)| v.clone()).unwrap_or_default()
}

/// `{**a, **b}`.
fn merged(mut a: D, b: D) -> D {
    for (k, v) in b {
        match a.iter_mut().find(|(x, _)| same_key(x, &k)) {
            Some(slot) => slot.1 = v,
            None => a.push((k, v)),
        }
    }
    a
}

fn same_key(a: &Value, b: &Value) -> bool {
    equal(a, b) && a.is_string() == b.is_string()
}

/// `{key: name, **w}` for a mapping `w`.
fn led(key: &str, name: &str, w: &Value) -> R<Value> {
    if !is_mapping(w) {
        return type_err("'{}' object is not a mapping", w);
    }
    Ok(dict_value(merged(vec![(s(key), s(name))], dict(w)?)))
}

/// `dict(v)`.
fn dict(v: &Value) -> R<D> {
    let empty_ok = matches!(
        py_type(v),
        "str" | "list" | "tuple" | "dict" | "set" | "bytes"
    );
    if !truthy(v) && !empty_ok {
        return type_err("'{}' object is not iterable", v);
    }
    py_dict(&Some(v.clone()))
}

/// `dict(v)` as a value.
fn copy(v: &Value) -> R<Value> {
    Ok(dict_value(dict(v)?))
}

/// `v.items()` (`name`: the method Python calls).
fn pairs_as(v: &Value, name: &str) -> R<D> {
    let refused = || {
        format!(
            "AttributeError: '{}' object has no attribute '{name}'",
            py_type(v)
        )
    };
    items_of(v).ok_or_else(refused)
}

fn pairs(v: &Value) -> R<D> {
    pairs_as(v, "items")
}

/// Python's TypeError, the value's type in place of `{}`.
fn type_err<T>(text: &str, v: &Value) -> R<T> {
    Err(format!("TypeError: {}", text.replace("{}", py_type(v))))
}

/// `float(v or default)`.
fn number_or(v: &Value, default: f64) -> R<f64> {
    if truthy(v) { number(v) } else { Ok(default) }
}

/// `v or default`.
fn or(v: Value, default: Value) -> Value {
    if truthy(&v) { v } else { default }
}

/// `v.get(key) or {}`.
fn get_or_dict(v: &Value, key: &str) -> R<Value> {
    Ok(or(at(v, key)?, json!({})))
}

/// `str(v or "")`.
fn text_or(v: &Value) -> R<String> {
    py_str(&or(v.clone(), s("")))
}

/// `for x in v`.
fn each(v: &Value) -> R<Vec<Value>> {
    iterate(v).ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(v)))
}

/// `v or ()`, iterated.
fn each_or(v: &Value) -> R<Vec<Value>> {
    if truthy(v) { each(v) } else { Ok(Vec::new()) }
}

/// A list or tuple's items (and a str's characters: what indexing and `len` see).
fn seq(v: &Value) -> Option<Vec<Value>> {
    match (marker(v), v) {
        (None, Value::Array(a)) | (Some(("$tuple", Value::Array(a))), _) => Some(a.clone()),
        (None, Value::String(t)) => Some(t.chars().map(|c| json!(c.to_string())).collect()),
        _ => None,
    }
}

/// `len(v or ())`.
fn len_or(v: &Value) -> R<usize> {
    let v = &or(v.clone(), json!([]));
    if let Some(items) = items_of(v) {
        return Ok(items.len());
    }
    match (marker(v), v) {
        (Some(("$set" | "$bytes", Value::Array(a))), _) => Ok(a.len()),
        _ => seq(v)
            .map(|x| x.len())
            .ok_or_else(|| format!("TypeError: object of type '{}' has no len()", py_type(v))),
    }
}

/// `v[key]` for a str key.
fn sub(v: &Value, key: &str) -> R<Value> {
    if let Some(items) = items_of(v) {
        let found = items.into_iter().find(|(k, _)| k.as_str() == Some(key));
        let repr = py_str(&json!([key]))?;
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: {}", &repr[1..repr.len() - 1]));
    }
    Err(match py_type(v) {
        t @ ("list" | "tuple") => {
            format!("TypeError: {t} indices must be integers or slices, not str")
        }
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        t => format!("TypeError: '{t}' object is not subscriptable"),
    })
}

/// `v[i]`.
fn idx(v: &Value, i: i64) -> R<Value> {
    if items_of(v).is_some() {
        let found = dict(v)?
            .into_iter()
            .find(|(k, _)| equal(k, &json!(i)) && !k.is_string());
        return found
            .map(|(_, x)| x)
            .ok_or_else(|| format!("KeyError: {i}"));
    }
    let Some(items) = seq(v) else {
        return type_err("'{}' object is not subscriptable", v);
    };
    let n = items.len() as i64;
    let at_ = if i < 0 { i + n } else { i };
    if at_ < 0 || at_ >= n {
        let what = if v.is_string() { "string" } else { py_type(v) };
        return Err(format!("IndexError: {what} index out of range"));
    }
    Ok(items[at_ as usize].clone())
}

/// `x in container`.
fn contains(container: &Value, x: &Value) -> R<bool> {
    if let Some(items) = items_of(container) {
        return Ok(items.iter().any(|(k, _)| same_key(k, x)));
    }
    match (container, x) {
        (Value::String(c), Value::String(t)) => Ok(c.contains(t.as_str())),
        (Value::String(_), _) => {
            type_err("'in <string>' requires string as left operand, not {}", x)
        }
        _ => Ok(each(container)?.iter().any(|y| equal(y, x))),
    }
}

/// `isinstance(v, (int, float))` (a bool is an int).
fn is_number(v: &Value) -> bool {
    matches!(py_type(v), "int" | "float" | "bool")
}

/// Python's `a OP b` for OP `<` (`less`) or `>`: numbers, strs and sequences; Python's TypeError for the rest.
fn cmp(a: &Value, b: &Value, less: bool) -> R<bool> {
    let pick = |o: std::cmp::Ordering| if less { o.is_lt() } else { o.is_gt() };
    if is_number(a) && is_number(b) {
        if py_type(a) != "float" && py_type(b) != "float" {
            return Ok(pick(py_int(a)?.cmp(&py_int(b)?)));
        }
        let (x, y) = (number(a)?, number(b)?);
        return Ok(if less { x < y } else { x > y });
    }
    match (a, b) {
        (Value::String(x), Value::String(y)) => Ok(pick(x.cmp(y))),
        _ if py_type(a) == py_type(b) && matches!(py_type(a), "list" | "tuple") => {
            let (xs, ys) = (seq(a).unwrap_or_default(), seq(b).unwrap_or_default());
            match xs.iter().zip(&ys).find(|(x, y)| !equal(x, y)) {
                Some((x, y)) => cmp(x, y, less),
                None => Ok(pick(xs.len().cmp(&ys.len()))),
            }
        }
        _ => Err(format!(
            "TypeError: '{}' not supported between instances of '{}' and '{}'",
            if less { "<" } else { ">" },
            py_type(a),
            py_type(b)
        )),
    }
}

fn lt(a: &Value, b: &Value) -> R<bool> {
    cmp(a, b, true)
}

/// `min(xs)` / `max(xs)`: the first extreme (each item compared with the one held, `<` or `>`).
fn extreme(xs: Vec<Value>, less: bool) -> R<Value> {
    let mut it = xs.into_iter();
    let what = if less { "min" } else { "max" };
    let mut best = it
        .next()
        .ok_or_else(|| format!("ValueError: {what}() arg is an empty sequence"))?;
    for x in it {
        if cmp(&x, &best, less)? {
            best = x;
        }
    }
    Ok(best)
}

/// `sorted(items, key=key, reverse=reverse)`: CPython 3.12's `list.sort` - the keys made first, the list reversed
/// around the sort when `reverse`; the first run counted, the rest put in by binary insertion, `<` alone (on fewer
/// than 64 keys exactly CPython's steps; on more the same order wherever `<` orders the keys).
fn sort_on<T>(items: Vec<T>, key: impl FnMut(&T) -> R<Value>, reverse: bool) -> R<Vec<T>> {
    let keys = all(&items, key)?;
    let mut v: Vec<(Value, T)> = keys.into_iter().zip(items).collect();
    if reverse {
        v.reverse();
    }
    let n = v.len();
    let mut run = n.min(2);
    if n >= 2 {
        let down = lt(&v[1].0, &v[0].0)?;
        while run < n && lt(&v[run].0, &v[run - 1].0)? == down {
            run += 1;
        }
        if down {
            v[..run].reverse();
        }
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + ((r - l) >> 1);
            if lt(&v[start].0, &v[p].0)? {
                r = p
            } else {
                l = p + 1
            }
        }
        let x = v.remove(start);
        v.insert(l, x);
    }
    if reverse {
        v.reverse();
    }
    Ok(v.into_iter().map(|(_, x)| x).collect())
}

/// `sorted(values)`.
fn sorted(values: Vec<Value>) -> R<Vec<Value>> {
    sort_on(values, |v| Ok(v.clone()), false)
}

/// `xs[:n]`.
fn head<T>(mut xs: Vec<T>, n: i64) -> Vec<T> {
    let len = xs.len() as i64;
    let end = if n < 0 { (len + n).max(0) } else { n.min(len) };
    xs.truncate(end as usize);
    xs
}

/// `a - b` where one side is the float `x` (`x_first`: `x - other`); Python's TypeError for what is no number.
fn minus(other: &Value, x: f64, x_first: bool) -> R<f64> {
    if !is_number(other) {
        let (l, r) = if x_first {
            ("float", py_type(other))
        } else {
            (py_type(other), "float")
        };
        return Err(format!(
            "TypeError: unsupported operand type(s) for -: '{l}' and '{r}'"
        ));
    }
    let o = number(other)?;
    Ok(if x_first { x - o } else { o - x })
}

/// `x ** y` for floats (C `pow`; a finite base whose result overflows is Python's OverflowError).
fn power(x: f64, y: f64) -> R<f64> {
    let got = x.powf(y);
    if got.is_infinite() && x.is_finite() {
        // CPython raises OverflowError(errno.ERANGE, strerror(ERANGE)) from float `**`
        let text = "Numerical result out of range"; // recorded-literal: the C library's strerror(ERANGE)
        let e = json!({"$error": {"type": "OverflowError", "message": format!("(34, '{text}')"), "args": [34, text]}});
        return Err(e.to_string());
    }
    Ok(got)
}

/// A float as Python holds it (an infinity or NaN as the bindings' marker).
fn flt(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({"$num": "NaN"}),
        x if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        x => json!(x),
    }
}

/// `round(x, 3)` for a float.
fn round3(x: f64) -> Value {
    flt(if x.is_finite() {
        format!("{x:.3}").parse().unwrap_or(x)
    } else {
        x
    })
}

/// `max(a, b)`: `a` unless `b > a`.
fn max_f(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

/// `math.dist(p, q)`.
fn dist(p: &Value, q: &Value) -> R<f64> {
    let (p, q) = (each(p)?, each(q)?);
    if p.len() != q.len() {
        return Err("ValueError: both points must have the same number of dimensions".into());
    }
    let real = |v: &Value| match is_number(v) {
        true => number(v),
        false => type_err("must be real number, not {}", v),
    };
    float_dist_rs::port::dist(all(&p, real)?, all(&q, real)?)
}

/// `str(x).strip()`.
fn stripped(x: &Value) -> R<String> {
    Ok(bearer_rs::port::py_strip(&py_str(x)?).to_owned())
}

// ------------------------------------------------------------------------------------------------ the index

/// Port of `index_of`: the place index a viewer payload carries, or None.
pub fn index_of(viewer: Option<Value>) -> Result<Option<Value>, String> {
    let got = go(|| Ok(index_in(&unlone(viewer.unwrap_or_default())?)?.unwrap_or_default()));
    got.map(|v| (!v.is_null()).then_some(v))
}

/// `v.get(key)` when `v` is a mapping, None otherwise.
fn inner(v: Option<Value>, key: &str) -> R<Option<Value>> {
    match v {
        Some(v) if is_mapping(&v) => Ok(Some(at(&v, key)?)),
        _ => Ok(None),
    }
}

fn index_in(viewer: &Value) -> R<Option<Value>> {
    if !is_mapping(viewer) {
        return Ok(None);
    }
    let surface = Some(at(viewer, "surface")?).filter(is_mapping);
    let mut got = inner(surface.clone(), "place_index")?.unwrap_or_default();
    if got.is_null() {
        got = at(viewer, "place_index")?;
    }
    if !(is_mapping(&got) && is_mapping(&at(&got, "faces")?)) {
        return Ok(None);
    }
    let mut out = dict(&got)?;
    let held = inner(inner(inner(surface, "fea")?, "through_wall")?, "held")?;
    if let Some(held) = held.filter(is_mapping)
        && truthy(&at(&held, "size_mm")?)
        && !out
            .iter()
            .any(|(k, _)| k.as_str() == Some("through_wall_held"))
    {
        out.push((s("through_wall_held"), copy(&held)?));
    }
    Ok(Some(dict_value(out)))
}

// ------------------------------------------------------------------------------------------------ the picks

/// `str(p.get("id") or "") if isinstance(p, Mapping) else str(p or "")`.
fn id_of(p: &Value) -> R<String> {
    text_or(&if is_mapping(p) {
        at(p, "id")?
    } else {
        p.clone()
    })
}

/// `plan_look.pick_ids(picks)`.
fn pick_ids(picks: &Value) -> R<Vec<String>> {
    let mut out: Vec<String> = Vec::new();
    for p in each_or(picks)? {
        let pid = id_of(&p)?;
        if !pid.is_empty() && !out.contains(&pid) {
            out.push(pid);
        }
    }
    out.truncate(MAX_PICKS);
    Ok(out)
}

/// `plan_look._label(picks)`.
fn labels_of(picks: &Value) -> R<Vec<(String, String)>> {
    let mut out: Vec<(String, String)> = Vec::new();
    for p in each_or(picks)? {
        if !is_mapping(&p) || !truthy(&at(&p, "id")?) || !truthy(&at(&p, "label")?) {
            continue;
        }
        let (id, label) = (py_str(&at(&p, "id")?)?, py_str(&at(&p, "label")?)?);
        match out.iter_mut().find(|(k, _)| *k == id) {
            Some(slot) => slot.1 = label,
            None => out.push((id, label)),
        }
    }
    Ok(out)
}

fn label_of(labels: &[(String, String)], pid: &str) -> Option<String> {
    labels
        .iter()
        .find(|(k, _)| k == pid)
        .map(|(_, v)| v.clone())
}

/// A Unicode decimal digit's value (`\d`, `int()`): its place in its run of ten.
fn digit(c: char) -> Option<u32> {
    use unicode_general_category::{GeneralCategory, get_general_category};
    let nd = |c: char| get_general_category(c) == GeneralCategory::DecimalNumber;
    if !nd(c) {
        return None;
    }
    let mut k = 0;
    while char::from_u32(u32::from(c) - k - 1).is_some_and(nd) {
        k += 1;
    }
    Some(k % 10)
}

/// `_NUM.search(text)` (`(\d+)$`, `$` also before a final newline): the trailing digits' value.
fn trailing(text: &str) -> Option<BigInt> {
    let body = text.strip_suffix('\n').unwrap_or(text);
    let digits: Vec<u32> = body.chars().rev().map_while(digit).collect();
    let value = digits.iter().rev().fold(BigInt::from(0), |n, d| n * 10 + d);
    (!digits.is_empty()).then_some(value)
}

/// `_nearest_name(faces, pid)`: the held face whose name is nearest the pick's, or "".
fn nearest_name(faces: &Value, pid: &str) -> R<String> {
    let (head_, tail) = pid.rsplit_once('_').unwrap_or(("", pid));
    let Some(want) = trailing(tail) else {
        return Ok(String::new());
    };
    let mut best: Option<(BigInt, String)> = None;
    for n in each(faces)? {
        let n = py_str(&n)?;
        if n.rsplit_once('_').map_or("", |(h, _)| h) != head_ {
            continue;
        }
        let Some(got) = trailing(&n) else { continue };
        let gap = num_traits::Signed::abs(&(got - &want));
        if best.as_ref().is_none_or(|(b, _)| gap < *b) {
            best = Some((gap, n));
        }
    }
    Ok(best.map(|(_, n)| n).unwrap_or_default())
}

/// `_sig_mm(pick)`: where a picked face is (its centre, mm) and its area (mm2), from the signature it carries.
fn sig_mm(pick: &Value) -> R<Option<(Vec<f64>, f64)>> {
    let got: R<Option<(Vec<f64>, f64)>> = (|| {
        let sig = if is_mapping(pick) {
            at(pick, "sig")?
        } else {
            Value::Null
        };
        let c = all(each(&sub(&sig, "centroid_m")?)?, |v| Ok(number(&v)? * 1e3))?;
        let a = number_or(&at(&sig, "area_m2")?, 0.0)? * 1e6;
        Ok((c.len() >= 3).then(|| (c[..3].to_vec(), a)))
    })();
    let caught = ["KeyError", "TypeError", "ValueError", "AttributeError"];
    match got {
        Err(e) if caught.iter().any(|c| e.starts_with(&format!("{c}:"))) => Ok(None),
        got => got,
    }
}

/// `_box_gap(row, at)`: how far a point is from a face's box (0 inside it), in mm; inf with no box.
fn box_gap(row: &Value, at_: &[f64]) -> R<f64> {
    let b = at(row, "box_mm")?;
    if !truthy(&b) || len_or(&b)? != 2 {
        return Ok(f64::INFINITY);
    }
    let (lo, hi) = (each(&idx(&b, 0)?)?, each(&idx(&b, 1)?)?);
    let mut d = Vec::new();
    for ((x, l), h) in at_.iter().zip(&lo).zip(&hi) {
        let (a, c) = (minus(l, *x, false)?, minus(h, *x, true)?);
        d.push(max_f(max_f(a, 0.0), c));
    }
    power(py_floats_rs::port::py_sum(d.iter().map(|v| v * v)), 0.5)
}

/// `_at_sig(index, pick)`: the region of a shell or brick index where a picked CAD face is: (name, on it).
fn at_sig(index: &Value, pick: &Value) -> R<(String, bool)> {
    let faces = get_or_dict(index, "faces")?;
    let pid = s(&id_of(pick)?);
    for (mid, row) in pairs(&get_or_dict(index, "mid_faces")?)? {
        if contains(&or(at(&row, "faces")?, json!([])), &pid)? && contains(&faces, &mid)? {
            return Ok((py_str(&mid)?, true));
        }
    }
    let nothing = (String::new(), false);
    let Some((c, area)) = sig_mm(pick)? else {
        return Ok(nothing);
    };
    if !truthy(&faces) {
        return Ok(nothing);
    }
    let rows = pairs_as(&faces, "values")?;
    let mut boxes = Vec::new();
    for (_, f) in &rows {
        let b = at(f, "box_mm")?;
        if len_or(&b)? == 2 {
            boxes.push(b);
        }
    }
    if boxes.is_empty() {
        return Ok(nothing);
    }
    let corner = |side: i64, i: i64, less: bool| -> R<Value> {
        extreme(all(&boxes, |b| idx(&idx(b, side)?, i))?, less)
    };
    let lo = all(0..3, |i| corner(0, i, true))?;
    let hi = all(0..3, |i| corner(1, i, false))?;
    let diag = max_f(dist(&json!(lo), &json!(hi))?, 1e-9);
    let (mut best, mut best_score, mut best_gap) = (String::new(), f64::INFINITY, f64::INFINITY);
    let here = json!(c);
    for (name, f) in &rows {
        let gap = box_gap(f, &c)?;
        let cen = or(at(f, "centre_mm")?, here.clone());
        let mut score = dist(&cen, &here)? / diag + gap / diag;
        if area > 0.0 && number_or(&at(f, "area_mm2")?, 0.0)? > 0.0 {
            score += 0.5 * (number(&sub(f, "area_mm2")?)? / area).ln().abs();
        }
        if score < best_score {
            (best, best_score, best_gap) = (py_str(name)?, score, gap);
        }
    }
    Ok((best, best_gap <= SIG_REACH * diag))
}

/// `int(v)` added to a sum when the value is said (`int(v or 0)`).
fn int_or_0(v: &Value) -> R<BigInt> {
    if truthy(v) {
        py_int(v)
    } else {
        Ok(BigInt::from(0))
    }
}

/// `_together(rows)`: several faces as one place - counts summed, the extremes of their sizes and quality.
fn together(rows: &[Value]) -> R<Value> {
    let mut out: D = vec![(s("faces"), json!(rows.len()))];
    let mut tris = BigInt::from(0);
    for r in rows {
        tris += int_or_0(&or(at(r, "tris")?, at(r, "elements")?))?;
    }
    out.push((s("tris"), turn_rs::port::int(&tris)));
    let mut edges = Vec::new();
    for r in rows {
        if len_or(&at(r, "edge_mm")?)? == 3 {
            edges.push(sub(r, "edge_mm")?);
        }
    }
    if !edges.is_empty() {
        let low = extreme(all(&edges, |e| idx(e, 0))?, true)?;
        let high = extreme(all(&edges, |e| idx(e, 2))?, false)?;
        out.push((s("edge_mm_range"), json!([low, high])));
        let mids = sorted(all(&edges, |e| idx(e, 1))?)?;
        let picked: Vec<Value> = mids
            .into_iter()
            .step_by((edges.len() / 8).max(1))
            .take(8)
            .collect();
        out.push((s("median_edge_mm_by_face"), json!(picked)));
    }
    let mut worst: Vec<(Value, D)> = Vec::new();
    for r in rows {
        for (k, q) in pairs(&get_or_dict(r, "quality")?)? {
            let low = truthy(&at(&q, "low")?);
            let take = match worst.iter().find(|(x, _)| equal(x, &k)) {
                None => true,
                Some((_, have)) => {
                    let mine = sub(&q, "worst")?;
                    cmp(&mine, &sub(&dict_value(have.clone()), "worst")?, low)?
                }
            };
            if take {
                let mut row = dict(&q)?;
                put(&mut row, "past_limit", json!(0));
                match worst.iter_mut().find(|(x, _)| equal(x, &k)) {
                    Some(slot) => slot.1 = row,
                    None => worst.push((k.clone(), row)),
                }
            }
        }
        for (k, q) in pairs(&get_or_dict(r, "quality")?)? {
            if let Some(slot) = worst.iter_mut().find(|(x, _)| equal(x, &k)) {
                let total =
                    py_int(&item(&slot.1, "past_limit"))? + int_or_0(&at(&q, "past_limit")?)?;
                put(&mut slot.1, "past_limit", turn_rs::port::int(&total));
            }
        }
    }
    for (_, q) in &mut worst {
        q.retain(|(k, _)| k.as_str() != Some("typical"));
    }
    if !worst.is_empty() {
        let worst = worst.into_iter().map(|(k, d)| (k, dict_value(d))).collect();
        out.push((s("worst_quality"), dict_value(worst)));
    }
    let mut tw = Vec::new();
    for r in rows {
        if !at(r, "through_wall")?.is_null() {
            tw.push(sub(r, "through_wall")?);
        }
    }
    if !tw.is_empty() {
        out.push((s("thinnest_through_wall"), extreme(tw, true)?));
    }
    Ok(dict_value(out))
}

/// `{**({"label": labels[pid]} if pid in labels else {}), **dict(row)}`.
fn labelled(labels: &[(String, String)], pid: &str, row: &Value) -> R<D> {
    let start = label_of(labels, pid).map_or_else(Vec::new, |l| vec![(s("label"), json!(l))]);
    Ok(merged(start, dict(row)?))
}

/// Port of `built_at`: the delivered mesh at the picked places.
pub fn built_at(index: Option<Value>, picks: Option<Value>) -> Result<Value, String> {
    go(|| {
        let index = unlone(index.unwrap_or_default())?;
        built(&index, &unlone(picks.unwrap_or_default())?)
    })
}

fn built(index: &Value, picks: &Value) -> R<Value> {
    let ids = pick_ids(picks)?;
    if ids.is_empty() || !truthy(index) {
        return Ok(json!({}));
    }
    let faces = get_or_dict(index, "faces")?;
    let labels = labels_of(picks)?;
    let mut out: D = vec![(s("what_this_is"), s(BUILT_NOTE))];
    let (mut got, mut bodies, mut missing): (D, D, Vec<Value>) = (vec![], vec![], vec![]);
    for pid in &ids {
        if contains(&faces, &s(pid))? {
            let row = labelled(&labels, pid, &sub(&faces, pid)?)?;
            got.push((s(pid), dict_value(row)));
            continue;
        }
        let mut mine = Vec::new();
        for n in each(&faces)? {
            if py_str(&n)?.starts_with(&format!("{pid}_")) {
                mine.push(copy(&sub(&faces, &py_str(&n)?)?)?);
            }
        }
        if !mine.is_empty() {
            let row = labelled(&labels, pid, &together(&mine)?)?;
            bodies.push((s(pid), dict_value(row)));
            continue;
        }
        let mut pick = s(pid);
        for p in each_or(picks)? {
            if is_mapping(&p) && id_of(&p)? == *pid {
                pick = p;
                break;
            }
        }
        let kind = at(index, "kind")?;
        let (region, on) = match POLY_KINDS.iter().any(|k| equal(&kind, &s(k))) {
            true => at_sig(index, &pick)?,
            false => (String::new(), false),
        };
        if !region.is_empty() && on {
            let mut row = labelled(&labels, pid, &sub(&faces, &region)?)?;
            let matched = json!({"region": region, "how": MATCHED});
            put(&mut row, "matched", matched);
            got.push((s(pid), dict_value(row)));
            continue;
        }
        let near = if region.is_empty() {
            nearest_name(&faces, pid)?
        } else {
            region
        };
        let label = label_of(&labels, pid).filter(|l| !l.is_empty());
        let label = json!(label.unwrap_or_else(|| pid.clone()));
        let mut row: D = vec![(s("pick"), label), (s("why"), s(NOT_HELD))];
        if !near.is_empty() {
            row.push((s("nearest_held"), json!(near)));
            row.push((s("nearest_numbers"), copy(&sub(&faces, &near)?)?));
        }
        missing.push(dict_value(row));
    }
    if !got.is_empty() {
        let rows: Vec<Value> = got.iter().map(|(_, v)| v.clone()).collect();
        out.push((s("faces"), dict_value(got)));
        if rows.len() > 1 {
            out.push((s("picked_faces_together"), together(&rows)?));
        }
    }
    if !bodies.is_empty() {
        out.push((s("bodies"), dict_value(bodies)));
    }
    if !missing.is_empty() {
        out.push((s("not_held"), json!(missing)));
    }
    let means = MEANS.lines().filter_map(|l| l.split_once('\t'));
    let means = means.map(|(k, v)| (s(k), s(v))).collect();
    out.push((s("means"), dict_value(means)));
    Ok(dict_value(out))
}

// ------------------------------------------------------------------------------------------------ the overview

/// `_wall_words(faces)`: a wall of the index said by its faces.
fn wall_words(faces: &Value) -> R<String> {
    let names = all(each(faces)?, |f| py_str(&f))?;
    Ok(match names.len() {
        0 => "a wall".into(),
        1 => format!("the wall under {}", names[0]),
        _ => format!("the wall between {}", names.join(" and ")),
    })
}

/// `v not in (None, "", [])` (and `()` where `tuple` is said).
fn said(v: &Value, tuple: bool) -> bool {
    let empty = |t: &str| py_type(v) == t && len_or(v).is_ok_and(|n| n == 0);
    !(v.is_null() || equal(v, &s("")) || empty("list") || (tuple && empty("tuple")))
}

/// Port of `held_said`: the walls the user's typed size held, as the chat is told them after the run.
pub fn held_said(held: Value) -> Result<Value, String> {
    go(|| held_words(&unlone(held)?))
}

fn held_words(held: &Value) -> R<Value> {
    let mut out: D = vec![
        (s("your_size_mm"), at(held, "size_mm")?),
        (s("walls_held"), at(held, "walls")?),
    ];
    if truthy(&at(held, "through")?) {
        out.push((s("planned_through_wall"), sub(held, "through")?));
        out.push((s("planned_at_wall_mm"), at(held, "thickness_mm")?));
    }
    out.push((s("what_this_is"), s(WALL_HELD_BUILT_NOTE)));
    let out = out.into_iter().filter(|(_, v)| said(v, false)).collect();
    Ok(dict_value(out))
}

/// The numbers a wall row takes from an index wall, a face (its size replaced), and a thin spot or band.
const WALL: [&str; 3] = ["thickness_mm", "measured_size_mm", "at_mm"];
const FACE: [&str; 3] = ["wall_mm", "wall_mm", "centre_mm"];
const SPOT: [&str; 3] = ["thickness_mm", "size_mm", "at_mm"];

/// A wall row as the overview lists it: `place` (its face or faces), `w["through_wall"]` and the other numbers.
fn wall_row(
    place: (&str, Value),
    w: &Value,
    keys: [&str; 3],
    where_: impl FnOnce() -> R<String>,
) -> R<Value> {
    let through = sub(w, "through_wall")?;
    let (wall, size, at_) = (at(w, keys[0])?, at(w, keys[1])?, at(w, keys[2])?);
    let where_ = where_()?;
    let mut out: D = vec![(s(place.0), place.1), (s("through_wall"), through)];
    for (k, v) in [("wall_mm", wall), ("size_mm", size), ("at_mm", at_)] {
        out.push((s(k), v));
    }
    out.push((s("where"), json!(where_)));
    Ok(dict_value(out))
}

/// Port of `overview`: with no pick, the thinnest walls and the worst faces by each quality measure.
pub fn overview(index: Option<Value>, n: Option<i64>) -> Result<Value, String> {
    go(|| overview_of(&unlone(index.unwrap_or_default())?, n.unwrap_or(OVERVIEW_N)))
}

fn overview_of(index: &Value, n: i64) -> R<Value> {
    if !truthy(index) {
        return Ok(json!({}));
    }
    let faces = get_or_dict(index, "faces")?;
    let rows = || pairs(&faces);
    let mut walls: Vec<Value> = Vec::new();
    if truthy(&at(index, "walls")?) {
        for w in each(&sub(index, "walls")?)? {
            let f = at(&w, "faces")?;
            let words = || wall_words(&or(f.clone(), json!([])));
            walls.push(wall_row(("faces", f.clone()), &w, WALL, words)?);
        }
    } else {
        for (k, v) in rows()? {
            if at(&v, "through_wall")?.is_null() {
                continue;
            }
            let k = py_str(&k)?;
            let words = || Ok(format!("the wall under {k}"));
            let mut row = pairs(&wall_row(("face", s(&k)), &v, FACE, words)?)?;
            row[3].1 = idx(&or(at(&v, "edge_mm")?, json!([null, null])), 1)?;
            walls.push(dict_value(row));
        }
    }
    for (k, v) in rows()? {
        for sp in each_or(&at(&v, "thin_spots")?)? {
            let k = py_str(&k)?;
            let words = || Ok(format!("a thin spot on {k}"));
            walls.push(wall_row(("face", s(&k)), &sp, SPOT, words)?);
        }
    }
    for (k, v) in rows()? {
        for b in each_or(&at(&v, "bands")?)? {
            let k = py_str(&k)?;
            let words = || {
                let from = or(at(&b, "from_edge_mm")?, json!([0, 0]));
                let with = py_str(&at(&b, "edge_with")?)?;
                let (a, z) = (py_str(&idx(&from, 0)?)?, py_str(&idx(&from, 1)?)?);
                Ok(format!(
                    "a band of {k} along its edge with {with}, {a}-{z} mm from it"
                ))
            };
            walls.push(wall_row(("face", s(&k)), &b, SPOT, words)?);
        }
    }
    let walls = sort_on(walls, |w| sub(w, "through_wall"), false)?;
    let mut out: D = Vec::new();
    if !walls.is_empty() {
        out.push((s("thinnest_walls"), json!(head(walls.clone(), n))));
    }
    let mut short: Vec<Value> = Vec::new();
    for (k, v) in rows()? {
        for w in each_or(&at(&v, "walls_short")?)? {
            short.push(led("face", &py_str(&k)?, &w)?);
        }
    }
    if !short.is_empty() {
        let elements = |w: &Value| Ok(or(at(w, "elements")?, json!(0)));
        let by_count = sort_on(short.clone(), elements, false)?;
        out.push((s("walls_short_of_their_count"), json!(head(by_count, n))));
    }
    if truthy(&at(index, "through_wall")?) {
        let whole = whole_wall(index, &faces, &walls, &short)?;
        out.push((s("through_wall_whole_mesh"), whole));
    }
    let held = at(index, "through_wall_held")?;
    let shorts = item(&out, "walls_short_of_their_count");
    if is_mapping(&held) && truthy(&at(&held, "size_mm")?) && truthy(&shorts) {
        out.retain(|(k, _)| k.as_str() != Some("walls_short_of_their_count"));
        let under = all(each(&shorts)?, |w| {
            let kept = dict(&w)?
                .into_iter()
                .filter(|(k, _)| !matches!(k.as_str(), Some("needed" | "ok")));
            Ok(dict_value(kept.collect()))
        })?;
        out.push((s("walls_under_2_at_your_size"), json!(under)));
    }
    worst_faces(&faces, n, &mut out)?;
    bricks(index, &faces, n, &mut out)?;
    if equal(&at(index, "kind")?, &s("polymesh")) {
        polymesh(index, &faces, n, &mut out)?;
    }
    if truthy(&at(index, "mid_faces")?) {
        let plates = all(pairs(&sub(index, "mid_faces")?)?, |(k, v)| {
            Ok((k, at(&v, "thickness_mm")?))
        })?;
        out.push((s("plate_thickness_by_mid_face"), dict_value(plates)));
    }
    if !out.is_empty() {
        out.push((s("what_this_is"), s(OVERVIEW_IS)));
    }
    Ok(dict_value(out))
}

/// The whole mesh's through-the-wall figure with its place (`overview`'s `through_wall_whole_mesh`).
fn whole_wall(index: &Value, faces: &Value, walls: &[Value], short: &[Value]) -> R<Value> {
    let mut whole = dict(&sub(index, "through_wall")?)?;
    let least = item(&whole, "min");
    let near = |v: &Value| -> R<bool> { Ok((number(v)? - number(&least)?).abs() <= 0.015) };
    let mut own = Vec::new();
    for w in short {
        if is_number(&least) && is_number(&at(w, "elements")?) && near(&sub(w, "elements")?)? {
            own.push(w.clone());
        }
    }
    let mut there = Vec::new();
    for w in walls {
        if is_number(&least) && near(&sub(w, "through_wall")?)? {
            there.push(w.clone());
        }
    }
    let own_first = match own.first() {
        Some(w) => truthy(&at(w, "spot")?) || truthy(&at(w, "band")?) || there.is_empty(),
        None => false,
    };
    if let (true, Some(w)) = (own_first, own.first()) {
        let kind = match (truthy(&at(w, "spot")?), truthy(&at(w, "band")?)) {
            (true, _) => "a thin spot on ",
            (_, true) => "a band along an edge of ",
            _ => "the wall at ",
        };
        let face = sub(w, "face")?;
        let mut words = format!("{kind}{}", py_str(&face)?);
        if truthy(&at(w, "from_edge_mm")?) {
            let from = sub(w, "from_edge_mm")?;
            let (a, z) = (py_str(&idx(&from, 0)?)?, py_str(&idx(&from, 1)?)?);
            words += &format!(", {a}-{z} mm from the edge");
        }
        put(&mut whole, "where", json!(words));
        put(&mut whole, "face", face.clone());
        put(&mut whole, "wall_mm", at(w, "thickness_mm")?);
        turn_rs::port::dicts::hashable(&face)?;
        let rows = pairs_as(faces, "get")?.into_iter();
        let row = rows
            .filter(|(k, _)| same_key(k, &face))
            .map(|(_, v)| v)
            .next();
        let centre = at(&or(row.unwrap_or_default(), json!({})), "centre_mm")?;
        put(&mut whole, "at_mm", centre);
    } else if let Some(w) = there.first() {
        put(&mut whole, "where", sub(w, "where")?);
        for key in ["face", "faces", "wall_mm", "size_mm", "at_mm"] {
            let val = at(w, key)?;
            if said(&val, true) {
                put(&mut whole, key, val);
            }
        }
    } else {
        put(&mut whole, "where", s(WALL_NOT_PLACED));
    }
    let held = at(index, "through_wall_held")?;
    if is_mapping(&held) && truthy(&at(&held, "size_mm")?) {
        whole.retain(|(k, _)| k.as_str() != Some("needed"));
        put(&mut whole, "your_size_held", held_words(&held)?);
    }
    Ok(dict_value(whole))
}

/// `[(str(f), v[group][key]) for f, v in faces.items() if key in (v.get(group) or {})]`, sorted by each's `worst`.
fn worst_rows(
    faces: &Value,
    group: &str,
    key: &Value,
    reverse: impl Fn(&[(String, Value)]) -> R<bool>,
) -> R<Vec<(String, Value)>> {
    let mut found = Vec::new();
    for (f, v) in pairs(faces)? {
        if contains(&get_or_dict(&v, group)?, key)? {
            found.push((py_str(&f)?, sub(&sub(&v, group)?, &py_str(key)?)?));
        }
    }
    let reverse = reverse(&found)?;
    sort_on(found, |(_, q)| sub(q, "worst"), reverse)
}

/// `overview`'s worst faces by each quality measure.
fn worst_faces(faces: &Value, n: i64, out: &mut D) -> R<()> {
    let mut keys: Vec<Value> = Vec::new();
    for (_, v) in pairs_as(faces, "values")? {
        for k in each_or(&at(&v, "quality")?)? {
            turn_rs::port::dicts::hashable(&k)?;
            if !keys.iter().any(|x| same_key(x, &k)) {
                keys.push(k);
            }
        }
    }
    let mut worst: D = Vec::new();
    for key in sorted(keys)? {
        let low = |found: &[(String, Value)]| match found.first() {
            Some((_, q)) => Ok(!truthy(&at(q, "low")?)),
            None => Ok(true),
        };
        let rows = head(worst_rows(faces, "quality", &key, low)?, n);
        let listed = all(rows, |(f, q)| {
            Ok(
                d!["face" => json!(f), "worst" => sub(&q, "worst")?, "typical" => sub(&q, "typical")?, "limit" => sub(&q, "limit")?, "past_limit" => sub(&q, "past_limit")?],
            )
        })?;
        worst.push((key, json!(listed)));
    }
    if !worst.is_empty() {
        out.push((s("worst_faces_by_measure"), dict_value(worst)));
    }
    Ok(())
}

/// `overview`'s brick rows for the whole mesh and the regions holding each worst brick.
fn bricks(index: &Value, faces: &Value, n: i64, out: &mut D) -> R<()> {
    if !truthy(&at(index, "bricks")?) {
        return Ok(());
    }
    let whole_mesh = sub(index, "bricks")?;
    out.push((s("bricks_whole_mesh"), copy(&whole_mesh)?));
    let mut by: D = Vec::new();
    for (key, whole) in pairs(&whole_mesh)? {
        let reverse = |_: &[(String, Value)]| Ok(!equal(&at(&whole, "op")?, &s(">=")));
        let rows = head(worst_rows(faces, "bricks", &key, reverse)?, n);
        let listed = all(rows, |(f, q)| {
            Ok(
                d!["region" => json!(f), "worst" => sub(&q, "worst")?, "past_limit" => sub(&q, "past_limit")?],
            )
        })?;
        by.push((key, json!(listed)));
    }
    out.push((s("worst_regions_by_brick_measure"), dict_value(by)));
    Ok(())
}

/// The CFD index's own words the overview passes on.
const CFD_SAID: [&str; 4] = [
    "layers_asked",
    "layers_not_measured",
    "y_plus_not_held",
    "y_plus_from",
];

/// `overview`'s CFD wall regions: where the layers are fewest and the first cell tallest.
fn polymesh(index: &Value, faces: &Value, n: i64, out: &mut D) -> R<()> {
    let regs = pairs(faces)?.into_iter().filter(|(_, v)| is_mapping(v));
    let regs: Vec<(String, Value)> = all(regs, |(k, v)| Ok((py_str(&k)?, v)))?;
    let mut lay = Vec::new();
    for (k, v) in &regs {
        if is_number(&at(&get_or_dict(v, "layers")?, "mean_found")?) {
            lay.push((k.clone(), v.clone()));
        }
    }
    if !lay.is_empty() {
        let lay = sort_on(lay, |(_, v)| sub(&sub(v, "layers")?, "mean_found"), false)?;
        let listed = all(head(lay, n), |(k, v)| {
            let start = dict(&d!["region" => json!(k), "centre_mm" => at(&v, "centre_mm")?])?;
            Ok(dict_value(merged(start, dict(&sub(&v, "layers")?)?)))
        })?;
        out.push((s("fewest_layers"), json!(listed)));
    }
    let mut tall = Vec::new();
    for (k, v) in &regs {
        if len_or(&at(v, "first_cell_mm")?)? == 3 {
            tall.push((k.clone(), v.clone()));
        }
    }
    if !tall.is_empty() {
        let mid = |v: &Value| idx(&sub(v, "first_cell_mm")?, 1);
        let tall = sort_on(tall, |(_, v)| mid(v), true)?;
        let rows = head(tall.clone(), n);
        let listed = all(rows, |(k, v)| {
            Ok(
                d!["region" => json!(k), "centre_mm" => at(&v, "centre_mm")?, "first_cell_mm" => sub(&v, "first_cell_mm")?],
            )
        })?;
        out.push((s("tallest_first_cell"), json!(listed)));
        let meds = sorted(all(&tall, |(_, v)| mid(v))?)?;
        let m = meds.len();
        let over = json!([meds[0], meds[m / 2], meds[m - 1]]);
        out.push((s("first_cell_over_the_wall_mm"), over));
    }
    for key in CFD_SAID {
        let v = at(index, key)?;
        if !v.is_null() && !equal(&v, &s("")) {
            out.push((s(key), sub(index, key)?));
        }
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------ the lookups

/// Port of `near_point`: the faces at a point, nearest first, with the thin spots and bands within reach.
pub fn near_point(index: Option<Value>, at_mm: Value, r: Value, n: i64) -> Result<Value, String> {
    go(|| {
        let index = unlone(index.unwrap_or_default())?;
        near(&index, &unlone(at_mm)?, &unlone(r)?, n)
    })
}

/// `sum((float(a) - float(b)) ** 2 for a, b in zip(at, c)) ** 0.5`.
fn gap_to(at_: &[f64], c: &Value) -> R<f64> {
    gap_of(all(at_.iter().zip(each(c)?), |(a, b)| Ok(a - number(&b)?))?)
}

/// `sum(d ** 2 for d in ds) ** 0.5`.
fn gap_of(ds: Vec<f64>) -> R<f64> {
    power(py_floats_rs::port::py_sum(all(ds, |d| power(d, 2.0))?), 0.5)
}

fn near(index: &Value, at_mm: &Value, radius_mm: &Value, n: i64) -> R<Value> {
    if !truthy(index) || !truthy(at_mm) || len_or(at_mm)? < 3 {
        return Ok(json!({}));
    }
    let faces = get_or_dict(index, "faces")?;
    let Some(point) = seq(at_mm) else {
        return type_err("'{}' object is not subscriptable", at_mm);
    };
    let at_ = all(head(point, 3), |v| number(&v))?;
    let r = max_f(number_or(radius_mm, 0.0)?, 0.0);
    let centre_gap = |v: &Value| match at(v, "centre_mm")? {
        c if truthy(&c) => gap_to(&at_, &c),
        _ => gap_of(at_.iter().map(|a| a - f64::INFINITY).collect()),
    };
    let rows = all(pairs(&faces)?, |(k, v)| Ok((py_str(&k)?, v)))?;
    let key = |(_, v): &(String, Value)| Ok(json!([flt(box_gap(v, &at_)?), flt(centre_gap(v)?)]));
    let ranked = sort_on(rows, key, false)?;
    let mut there = Vec::new();
    for (k, v) in &ranked {
        if box_gap(v, &at_)? <= r {
            there.push((k.clone(), v.clone()));
        }
    }
    let at_said = at_.iter().map(|v| round3(*v)).collect::<Vec<_>>();
    let mut out: D = vec![(s("at_mm"), json!(at_said)), (s("radius_mm"), round3(r))];
    if there.is_empty() {
        if let Some((k, v)) = ranked.first() {
            out.push((s("not_held"), s(NOTHING_NEAR)));
            out.push((s("nearest_held"), json!(k)));
            out.push((s("nearest_gap_mm"), round3(box_gap(v, &at_)?)));
            out.push((s("nearest_numbers"), copy(v)?));
        }
        return Ok(dict_value(out));
    }
    let here = all(head(there.clone(), n), |(k, v)| Ok((json!(k), copy(&v)?)))?;
    out.push((s("faces_there"), dict_value(here)));
    if there.len() as i64 > n {
        out.push((s("more_faces_there"), json!(there.len() as i64 - n)));
    }
    let reach = max_f(r, 1e-9) * 3.0;
    let mut walls = Vec::new();
    for (k, v) in &there {
        let mut both = each_or(&at(v, "thin_spots")?)?;
        both.extend(each_or(&at(v, "bands")?)?);
        for w in both {
            if truthy(&at(&w, "at_mm")?) && gap_to(&at_, &sub(&w, "at_mm")?)? <= reach {
                walls.push(led("face", k, &w)?);
            }
        }
    }
    if !walls.is_empty() {
        let walls = sort_on(walls, |w| sub(w, "through_wall"), false)?;
        out.push((s("thin_walls_there"), json!(head(walls, n))));
    }
    out.push((s("what_this_is"), s(POINT_IS)));
    Ok(dict_value(out))
}

/// `str(kind or "").strip().lower().rstrip("s")`, then the words that mean the same kind.
fn kind_word(kind: &str) -> String {
    let k = display_names_rs::port::lower(bearer_rs::port::py_strip(kind));
    let k = match k.trim_end_matches('s') {
        "thin_wall" => "wall",
        "thin_spot" | "spot" => "wall_spot",
        "band" => "taper",
        "hole_wall" => "hole",
        "flange" => "part",
        other => other,
    };
    k.to_owned()
}

/// Port of `by_kind`: the faces the plan made a `kind` of place, with their numbers.
pub fn by_kind(index: Option<Value>, kind: String, n: i64) -> Result<Value, String> {
    go(|| kind_of(&unlone(index.unwrap_or_default())?, &kind, n))
}

fn kind_of(index: &Value, kind: &str, n: i64) -> R<Value> {
    let kind = kind_word(kind);
    let k = s(&kind);
    let faces = if truthy(index) {
        get_or_dict(index, "faces")?
    } else {
        json!({})
    };
    let mut rounds = Vec::new();
    for r in each_or(&at(&or(index.clone(), json!({})), "round_places")?)? {
        if equal(&at(&r, "kind")?, &k) {
            rounds.push(r);
        }
    }
    if !rounds.is_empty() {
        let rounds = sort_on(
            rounds,
            |r| Ok(or(at(r, "per_quarter_turn")?, json!(0))),
            false,
        )?;
        let is = format!(
            "measured on the delivered mesh: each {kind} the plan made, its faces together (measured_size_mm is as built; planned_size_mm is the plan's target before the run)"
        );
        let how_many = rounds.len();
        return Ok(
            d!["kind" => k, "places" => json!(head(rounds, n)), "how_many" => json!(how_many), "what_this_is" => json!(is)],
        );
    }
    let mut got = Vec::new();
    for (f, v) in pairs(&faces)? {
        for z in each_or(&at(&v, "planned")?)? {
            if equal(&at(&z, "kind")?, &k) {
                got.push((py_str(&f)?, v));
                break;
            }
        }
    }
    let poly = truthy(index)
        && POLY_KINDS
            .iter()
            .any(|p| at(index, "kind").is_ok_and(|x| equal(&x, &s(p))));
    if got.is_empty() && poly && ["hole", "bore", "fillet", "round"].contains(&kind.as_str()) {
        for (f, v) in pairs(&faces)? {
            if truthy(&at(&v, "radius_mm")?) {
                got.push((py_str(&f)?, v));
            }
        }
    }
    if got.is_empty() {
        return Ok(json!({}));
    }
    let got = sort_on(
        got,
        |(_, v)| idx(&or(at(v, "edge_mm")?, json!([0, 0])), 1),
        false,
    )?;
    let how_many = got.len();
    let listed = all(head(got, n), |(f, v)| Ok((json!(f), copy(&v)?)))?;
    let is = format!("measured on the delivered mesh: the faces the plan made a {kind} of place");
    Ok(
        d!["kind" => k, "faces" => dict_value(listed), "how_many" => json!(how_many), "what_this_is" => json!(is)],
    )
}

/// Port of `worst_by`: the `n` worst faces by one quality measure (or every measure when it is not one held).
pub fn worst_by(index: Option<Value>, measure: String, n: i64) -> Result<Value, String> {
    go(|| worst_of(&unlone(index.unwrap_or_default())?, &measure, n))
}

fn worst_of(index: &Value, measure: &str, n: i64) -> R<Value> {
    let seen = get_or_dict(&overview_of(index, n)?, "worst_faces_by_measure")?;
    let key = display_names_rs::port::lower(bearer_rs::port::py_strip(measure)).replace(' ', "_");
    if contains(&seen, &s(&key))? {
        return Ok(json!({"measure": key, "worst_faces": sub(&seen, &key)?}));
    }
    let got = json!({ "worst_faces_by_measure": seen.clone() });
    Ok(if truthy(&seen) { got } else { json!({}) })
}

/// Port of `look`: one lookup, as the chat model asks it (the look_up_mesh tool). Never raises.
pub fn look(index: Option<Value>, r#where: Option<Value>) -> Result<Value, String> {
    go(|| {
        let index = unlone(index.unwrap_or_default())?;
        match looked(&index, &unlone(r#where.unwrap_or_default())?) {
            Err(e) if !e.contains("is not read by this port") => {
                let marked: Option<Value> = serde_json::from_str(&e).ok();
                let class = match marked.as_ref().and_then(|m| m.pointer("/$error/type")) {
                    Some(Value::String(t)) => t.as_str(),
                    _ => e.split_once(':').map_or(e.as_str(), |(c, _)| c),
                };
                Ok(json!({ "not_held": format!("the lookup failed ({class})") }))
            }
            got => got,
        }
    })
}

fn looked(index: &Value, w: &Value) -> R<Value> {
    let w = dict_value(if truthy(w) { dict(w)? } else { Vec::new() });
    if !truthy(index) {
        return Ok(json!({ "not_held": NO_INDEX }));
    }
    let asked = at(&w, "n")?;
    let asked = if truthy(&asked) {
        py_int(&asked)?
    } else {
        OVERVIEW_N.into()
    };
    let n = i64::try_from(asked.clamp(BigInt::from(1), BigInt::from(12))).unwrap_or(OVERVIEW_N);
    let mut out: D = Vec::new();
    let mut faces = Vec::new();
    for f in each_or(&at(&w, "faces")?)? {
        if !stripped(&f)?.is_empty() {
            faces.push(json!(stripped(&f)?.replace(' ', "_")));
        }
    }
    if !faces.is_empty() {
        out.push((s("at_faces"), built(index, &json!(faces))?));
    }
    if truthy(&at(&w, "point_mm")?) {
        let point = json!(each(&sub(&w, "point_mm")?)?);
        let radius = flt(number_or(&at(&w, "radius_mm")?, 2.0)?);
        out.push((s("at_point"), near(index, &point, &radius, n)?));
    }
    if truthy(&at(&w, "kind")?) {
        let kind = py_str(&sub(&w, "kind")?)?;
        let got = kind_of(index, &kind, n)?;
        let not_held =
            json!({ "not_held": format!("the plan made no {kind} of place on this part") });
        out.push((s("by_kind"), or(got, not_held)));
    }
    if truthy(&at(&w, "worst_by")?) {
        let measure = py_str(&sub(&w, "worst_by")?)?;
        out.push((s("worst"), worst_of(index, &measure, n)?));
    }
    if out.is_empty() {
        out.push((s("overview"), overview_of(index, n)?));
    }
    Ok(dict_value(out))
}
