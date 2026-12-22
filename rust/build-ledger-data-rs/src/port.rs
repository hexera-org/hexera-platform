//! The Rust port of `src/meshpipeline/application/build_ledger_data.py`: the data behind the
//! workspace's plots and panels, shaped from a part's builds (as `Build.model_dump(mode="json")`
//! gives them). Values arrive in rust-anything's recording encoding (plain JSON plus one-key `$`
//! markers); every helper answers what CPython 3.12 answers for the value the encoding stands for.

#![forbid(unsafe_code)]

use std::cmp::Ordering::{self, Equal, Greater, Less};

use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::{float, g};
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::dicts::py_dict;
use turn_rs::port::{at, capitalize, commas, int, is_mapping, items, number, py_int, py_str};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `FIELDS`, one `key|label|unit|kind|better` per `;` (kind `s` a setting, `m` a measure).
const FIELDS: &str = "base_size_mm|Base size|mm|s|;growth|Growth||s|;layers|Layers||s|;\
    first_layer_mm|First layer|mm|s|;layer_growth|Layer growth||s|;\
    layer_total_mm|Layer total height|mm|s|;count_target|Count aimed at||s|;\
    element_kind|Element kind||s|;element_order|Element order||s|;volume_mesher|Volume mesher||s|;\
    local_sizes|Local sizes||s|;cells|Cells||m|low;nodes|Nodes||m|low;worst_shape|Worst shape||m|high;\
    under_floor|Cells under the shape floor||m|low;inverted|Inverted elements||m|low;\
    size_min_mm|Smallest size|mm|m|;size_median_mm|Median size|mm|m|;size_max_mm|Largest size|mm|m|;\
    growth_max|Largest growth||m|low;layers_built|Layers built||m|high;layer_cover_pct|Layer cover|%|m|high;\
    first_layer_built_mm|First layer built|mm|m|;y_plus_est_max|y+ estimate, highest||m|;\
    y_plus_est_min|y+ estimate, lowest||m|;cad_gap_max_mm|Distance to CAD, largest|mm|m|low;\
    cells_across_min|Fewest cells across a wall||m|high;max_non_ortho|Worst non-orthogonality|°|m|low;\
    max_skewness|Worst skewness||m|low;seconds|Build time|s|m|low";
const BUILD_FIELD: &str = "build";
const NEAR: f64 = 0.8;
const ADD_TYPES: &str = "TypeError: unsupported operand type(s) for +:";
/// 2**127: past it a float's integer value no longer fits an `i128`.
const BIG: f64 = 1.7014118346046923e38;
// ------------------------------------------------------------------------------- Python values
/// A Python number: an int, an int past `i128` (as its float value), or a float.
#[derive(Clone, Copy, Debug)]
enum N {
    I(i128),
    B(f64),
    F(f64),
}

/// An int as a number here.
fn whole(n: &BigInt) -> N {
    n.to_string()
        .parse()
        .map_or_else(|_| N::B(as_float(n)), N::I)
}

/// An int past `i128` as its nearest float, infinite past every float.
fn as_float(n: &BigInt) -> f64 {
    n.to_string().parse().unwrap_or(f64::NAN)
}

fn attr(v: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        type_name(v)
    )
}

/// `v` when `isinstance(v, (int, float))`; a bool only with `bools`.
fn num(v: &Value, bools: bool) -> Option<N> {
    match type_name(v) {
        "float" => float(v).map(N::F),
        "int" => py_int(v).ok().as_ref().map(whole),
        "bool" if bools => Some(N::I(i128::from(*v == Value::Bool(true)))),
        _ => None,
    }
}

/// `(v or {}).items()`.
fn pairs(v: &Value) -> R<Vec<(Value, Value)>> {
    if truthy(v) && !is_mapping(v) {
        return Err(attr(v, "items"));
    }
    py_dict(&Some(v.clone()))
}

/// `hash(v)`, for its `TypeError` only.
fn hash(v: &Value) -> R<()> {
    match type_name(v) {
        kind @ ("list" | "set" | "dict") => Err(format!("TypeError: unhashable type: '{kind}'")),
        "tuple" => iterate(v)?.iter().try_for_each(hash),
        _ => Ok(()),
    }
}

/// `a == b` for hashable values where Python compares by identity first (dict and set lookups, tuple items): every
/// NaN the recording (and `json.loads`) gives is the one `float('nan')` object, so a NaN is the same as a NaN there.
fn py_eq(a: &Value, b: &Value) -> bool {
    if let (Some(x), Some(y)) = (num(a, true), num(b, true)) {
        let nan = |n| matches!(n, N::F(f) if f.is_nan());
        return (nan(x) && nan(y)) || num_cmp(x, y) == Some(Equal);
    }
    match (type_name(a), type_name(b)) {
        ("tuple", "tuple") => match (iterate(a), iterate(b)) {
            (Ok(x), Ok(y)) => x.len() == y.len() && x.iter().zip(&y).all(|(p, q)| py_eq(p, q)),
            _ => false,
        },
        _ => a == b,
    }
}

// ------------------------------------------------------------------------------------- numbers
/// `float(n)`.
fn to_f(n: N) -> R<f64> {
    match n {
        N::I(i) => Ok(i as f64),
        N::B(f) if f.is_infinite() => {
            Err("OverflowError: int too large to convert to float".into())
        }
        N::B(f) | N::F(f) => Ok(f),
    }
}

/// A float against an int, exactly, as Python compares them.
fn cmp_fi(x: f64, i: i128) -> Option<Ordering> {
    let t = x.trunc();
    match () {
        _ if x.is_nan() => None,
        _ if t >= BIG => Some(Greater),
        _ if t < -BIG => Some(Less),
        _ => Some((t as i128).cmp(&i).then(x.partial_cmp(&t)?)),
    }
}

fn num_cmp(a: N, b: N) -> Option<Ordering> {
    match (a, b) {
        (N::I(x), N::I(y)) => Some(x.cmp(&y)),
        (N::F(x) | N::B(x), N::I(i)) => cmp_fi(x, i),
        (N::I(i), N::F(x) | N::B(x)) => cmp_fi(x, i).map(Ordering::reverse),
        (N::F(x) | N::B(x), N::F(y) | N::B(y)) => x.partial_cmp(&y),
    }
}

/// A float as the recording writes it.
fn fl(x: f64) -> Value {
    match x {
        _ if x.is_nan() => json!({"$num": "NaN"}),
        _ if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        _ if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        _ => json!(x),
    }
}

/// An int as the recording writes it.
fn out_int(n: N) -> Value {
    match n {
        N::I(i) => i64::try_from(i).map_or_else(|_| json!({"$int": i.to_string()}), |i| json!(i)),
        N::B(f) | N::F(f) => json!({"$int": format!("{f:.0}")}),
    }
}

/// `int(n)` for a number.
fn int_n(n: N) -> R<N> {
    match n {
        N::F(f) if f.is_nan() => Err("ValueError: cannot convert float NaN to integer".into()),
        N::F(f) if f.is_infinite() => {
            Err("OverflowError: cannot convert float infinity to integer".into())
        }
        N::F(f) if f.trunc().abs() < BIG => Ok(N::I(f.trunc() as i128)),
        N::F(f) => Ok(N::B(f.trunc())),
        n => Ok(n),
    }
}

// ----------------------------------------------------------------------------------- str / repr
// ---------------------------------------------------------------------------------- formatting
/// `_fmt(v)` for a number `v` whose value is `n`.
fn fmt(v: &Value, n: N) -> R<String> {
    if let N::F(f) = n {
        return Ok(match f.abs() {
            a if a >= 1e6 => format!("{} M", g(f / 1e6, 3)),
            _ if f.fract() == 0.0 => commas(&BigInt::from(f as i64)),
            a if a < 1.0 => {
                let two = format!("{f:.2}");
                if two.parse() == Ok(f) { two } else { g(f, 3) }
            }
            _ => g(f, 4),
        });
    }
    let whole = py_int(v)?;
    let d = whole.to_string();
    if d.trim_start_matches('-').len() < 7 {
        return Ok(commas(&whole));
    }
    let q: f64 = format!("{d}e-6")
        .parse()
        .map_err(|e| format!("ValueError: {e}"))?;
    if q.is_infinite() {
        return Err("OverflowError: integer division result too large for a float".into());
    }
    Ok(format!("{} M", g(q, 3)))
}

// -------------------------------------------------------------------------------------- fields
/// The catalogue entry of `key`: its index and `[key, label, unit, kind, better]`.
fn field(key: &str) -> Option<(usize, Vec<&'static str>)> {
    FIELDS
        .split(';')
        .map(|f| f.split('|').collect::<Vec<_>>())
        .enumerate()
        .find(|(_, f)| f[0] == key)
}

fn info(key: &str) -> Value {
    let (label, unit, kind, better) = match field(key) {
        Some((_, f)) => (
            f[1].into(),
            f[2],
            if f[3] == "s" { "setting" } else { "measure" },
            f[4],
        ),
        None => (capitalize(&key.replace('_', " ")), "", "measure", ""),
    };
    let mut out = json!({"key": key, "label": label, "unit": unit, "kind": kind});
    if !better.is_empty() {
        out["better"] = json!(better);
    }
    out
}

/// A fact key as `field_info` takes it: a str, else the `AttributeError` of `key.replace`.
fn str_key(k: &Value) -> R<&str> {
    k.as_str().ok_or_else(|| attr(k, "replace"))
}

/// `(0 if a setting else 1, the catalogue's index or 10_000)`.
fn rank(key: &str) -> (u8, usize) {
    field(key).map_or((1, 10_000), |(i, f)| (u8::from(f[3] != "s"), i))
}

/// The keys of `FIELDS` whose kind is "setting", in the catalogue's order.
pub fn setting_keys() -> Vec<&'static str> {
    FIELDS
        .split(';')
        .map(|f| f.split('|').collect::<Vec<_>>())
        .filter(|f| f.len() > 3 && f[3] == "s")
        .map(|f| f[0])
        .collect()
}

/// Port of `field_info`.
pub fn field_info(key: String) -> Result<Value, String> {
    Ok(info(&key))
}

/// Port of `fields_of`.
pub fn fields_of(builds: Value) -> Result<Vec<Value>, String> {
    let mut have: Vec<Value> = vec![];
    for b in iterate(&builds)? {
        for (k, v) in pairs(&at(&b, "facts")?)? {
            if !v.is_null() && !have.iter().any(|h| py_eq(h, &k)) {
                have.push(k);
            }
        }
    }
    let mut keys = have
        .iter()
        .map(|k| str_key(k).map(|s| (rank(s), s)))
        .collect::<R<Vec<_>>>()?;
    keys.sort();
    Ok(keys.into_iter().map(|(_, k)| info(k)).collect())
}

// -------------------------------------------------------------------------------------- series
/// `_value(build, key)`.
fn value(b: &Value, key: &Value) -> R<Value> {
    if !truthy(key) {
        return Ok(Value::Null);
    }
    if key.as_str() == Some(BUILD_FIELD) {
        return at(b, "number");
    }
    let facts = at(b, "facts")?;
    if truthy(&facts) && !is_mapping(&facts) {
        return Err(attr(&facts, "get"));
    }
    hash(key)?;
    let held = pairs(&facts)?.into_iter().find(|(k, _)| py_eq(k, key));
    Ok(held.map_or(Value::Null, |(_, v)| v))
}

/// `int(b.get("number") or 0)`.
fn build_number(b: &Value) -> R<N> {
    match at(b, "number")? {
        n if truthy(&n) => Ok(whole(&py_int(&n)?)),
        _ => Ok(N::I(0)),
    }
}

/// The names of the checks whose result is one of `results`.
fn names(checks: &[Value], results: &[&str]) -> R<Vec<String>> {
    let mut out = vec![];
    for c in checks {
        if at(c, "result")?
            .as_str()
            .is_some_and(|r| results.contains(&r))
        {
            out.push(py_str(&at(c, "name")?)?);
        }
    }
    Ok(out)
}

/// Port of `series_of`.
pub fn series_of(spec: Value, builds: Value) -> Result<Value, String> {
    let sget = |k: &str| at(&spec, k);
    let kind = match sget("kind")? {
        k if truthy(&k) => py_str(&k)?,
        _ => "scatter".into(),
    };
    let want: Vec<N> = items(&sget("builds")?)?
        .iter()
        .filter_map(|n| num(n, false))
        .filter(|n| !matches!(n, N::F(_)))
        .collect();
    let builds = iterate(&builds)?;
    let mut chosen = vec![];
    for b in &builds {
        if want.is_empty() || {
            let n = build_number(b)?;
            want.iter().any(|w| num_cmp(*w, n) == Some(Equal))
        } {
            chosen.push(b);
        }
    }
    let (mut x_key, y_key) = (sget("x")?, sget("y")?);
    if kind == "bar" && !truthy(&x_key) {
        x_key = json!(BUILD_FIELD);
    }
    let with_checks = sget("checks")? != Value::Bool(false);
    let mut sorted = chosen
        .iter()
        .map(|b| Ok((build_number(b)?, *b)))
        .collect::<R<Vec<_>>>()?;
    sorted.sort_by(|a, b| num_cmp(a.0, b.0).unwrap_or(Equal));
    let mut points = vec![];
    for (_, b) in sorted {
        let (x, y) = (value(b, &x_key)?, value(b, &y_key)?);
        if x.is_null() || (kind != "histogram" && y.is_null()) {
            continue;
        }
        let checks = items(&if with_checks {
            at(b, "checks")?
        } else {
            Value::Null
        })?;
        let n = pairs(b)?.into_iter().find(|(k, _)| k == "number");
        let (_, n) = n.ok_or("KeyError: 'number'")?;
        let y = if kind == "histogram" { Value::Null } else { y };
        let mut p = json!({"build": int(&py_int(&n)?), "x": x, "y": y});
        p["c"] = value(b, &sget("colour_by")?)?;
        p["line"] = value(b, &sget("lines_by")?)?;
        let mut fails = names(&checks, &["failed", "not_measured"])?;
        let mut unmeasured = names(&checks, &["not_measured"])?;
        // a mesh delivered with concerns, or that nobody reviewed, never passes
        let status = at(b, "status")?;
        if with_checks && (status == "concerns" || status == "not_reviewed") {
            fails.push("review".to_owned());
            if status == "not_reviewed" {
                unmeasured.push("review".to_owned());
            }
        }
        p["fails"] = json!(fails);
        if !unmeasured.is_empty() {
            p["unmeasured"] = json!(unmeasured);
        }
        points.push(p);
    }
    let mut out = json!({"points": points, "limits": []});
    if with_checks {
        out["limits"] = json!(limits(&chosen, &fields_set(&[&x_key, &y_key])?)?);
    }
    let spread = if kind == "scatter" || kind == "line" {
        spread(&chosen, &x_key, &y_key)?
    } else {
        vec![]
    };
    if !spread.is_empty() {
        out["spread"] = json!(spread);
    }
    Ok(out)
}

/// `{k for k in keys if k}`.
fn fields_set<'a>(keys: &[&'a Value]) -> R<Vec<&'a Value>> {
    let fields: Vec<&Value> = keys.iter().copied().filter(|k| truthy(k)).collect();
    fields.iter().try_for_each(|k| hash(k))?;
    Ok(fields)
}

fn limits(builds: &[&Value], fields: &[&Value]) -> R<Vec<Value>> {
    let (mut seen, mut out) = (Vec::<[Value; 3]>::new(), vec![]);
    for b in builds {
        for c in items(&at(b, "checks")?)? {
            let (f, op, lim) = (at(&c, "field")?, at(&c, "op")?, at(&c, "limit")?);
            if type_name(&f) != "set" {
                hash(&f)?; // a set is looked up as a frozenset
            }
            let Some(n) = num(&lim, false).filter(|_| fields.iter().any(|k| py_eq(k, &f))) else {
                continue;
            };
            hash(&op)?;
            if seen
                .iter()
                .any(|[a, b, c]| py_eq(a, &f) && py_eq(b, &op) && py_eq(c, &lim))
            {
                continue;
            }
            out.push(json!({"field": f, "op": op, "value": lim, "label": format!("limit {}", fmt(&lim, n)?)}));
            seen.push([f, op, lim]);
        }
    }
    Ok(out)
}

/// Port of `limits_of`.
pub fn limits_of(builds: Value, keys: Value) -> Result<Vec<Value>, String> {
    let keys = iterate(&keys)?;
    let fields = fields_set(&keys.iter().collect::<Vec<_>>())?;
    limits(&iterate(&builds)?.iter().collect::<Vec<_>>(), &fields)
}

/// Builds with the same settings: the settings, and the builds.
type Group<'a> = (Vec<(Value, Value)>, Vec<&'a Value>);

fn spread(builds: &[&Value], x_key: &Value, y_key: &Value) -> R<Vec<Value>> {
    let mut groups: Vec<Group> = vec![];
    for &b in builds {
        let mut s = vec![];
        for (k, v) in pairs(&at(b, "facts")?)? {
            if rank(str_key(&k)?).0 == 0 {
                s.push((k, v));
            }
        }
        s.sort_by(|a, b| a.0.as_str().cmp(&b.0.as_str()));
        if s.is_empty() || value(b, x_key)?.is_null() || num(&value(b, y_key)?, true).is_none() {
            continue;
        }
        s.iter().try_for_each(|(_, v)| hash(v))?;
        let same = |g: &&mut Group| {
            g.0.len() == s.len()
                && g.0
                    .iter()
                    .zip(&s)
                    .all(|(a, c)| a.0 == c.0 && py_eq(&a.1, &c.1))
        };
        match groups.iter_mut().find(same) {
            Some(g) => g.1.push(b),
            None => groups.push((s, vec![b])),
        }
    }
    let mut out = vec![];
    for (_, members) in groups.iter().filter(|g| g.1.len() > 1) {
        let ys = members
            .iter()
            .map(|b| number(&value(b, y_key)?))
            .collect::<R<Vec<f64>>>()?;
        let lo = ys.iter().fold(ys[0], |m, &y| if y < m { y } else { m });
        let hi = ys.iter().fold(ys[0], |m, &y| if y > m { y } else { m });
        out.push(json!({"x": value(members[0], x_key)?, "y_min": fl(lo), "y_max": fl(hi), "n": members.len()}));
    }
    Ok(out)
}

/// Port of `spread_of`.
pub fn spread_of(builds: Value, x_key: Value, y_key: Value) -> Result<Vec<Value>, String> {
    spread(
        &iterate(&builds)?.iter().collect::<Vec<_>>(),
        &x_key,
        &y_key,
    )
}

// ----------------------------------------------------------------------------------- histogram
fn band(mid: f64, limit: Option<N>, low: bool, best: Option<N>, past: bool) -> R<&'static str> {
    let near = |c: bool| if c { "near" } else { "ok" };
    let Some(lim) = limit.filter(|_| !past) else {
        return Ok(if past { "past" } else { "ok" });
    };
    let cmp = num_cmp(N::F(mid), lim);
    Ok(match (low, best) {
        (true, _) if matches!(cmp, Some(Less | Equal)) => "past",
        (true, Some(best)) => {
            let bad = to_f(best)? - mid;
            let lim_bad = match (best, lim) {
                (N::I(x), N::I(y)) if x.checked_sub(y).is_some() => N::I(x - y),
                _ => N::F(to_f(best)? - to_f(lim)?),
            };
            near(num_cmp(lim_bad, N::I(0)) == Some(Greater) && bad >= NEAR * to_f(lim_bad)?)
        }
        (true, None) => near(mid <= to_f(lim)? / NEAR),
        _ if matches!(cmp, Some(Greater | Equal)) => "past",
        _ => near(mid >= NEAR * to_f(lim)?),
    })
}

/// `sum(items)` as CPython 3.12 adds: exact ints while they fit a C long, then floats with
/// Neumaier's compensation (ints that fit a C long added plainly), then plain `+`.
fn py_sum(items: &[Value]) -> R<N> {
    let long = |n: i128| i64::try_from(n).ok();
    let (mut acc, mut c, mut fast) = (N::I(0), 0.0, true);
    let settle = |acc: N, c: f64, fast: bool| match acc {
        N::F(f) if fast && c != 0.0 && c.is_finite() => N::F(f + c),
        acc => acc,
    };
    for v in items {
        match (acc, num(v, true)) {
            (N::I(i), Some(N::I(b))) if fast && long(b).is_some() && long(i + b).is_some() => {
                acc = N::I(i + b)
            }
            (N::F(f), Some(N::F(x))) if fast => {
                let t = f + x;
                c += if f.abs() >= x.abs() {
                    (f - t) + x
                } else {
                    (x - t) + f
                };
                acc = N::F(t);
            }
            (N::F(f), Some(N::I(b))) if fast && long(b).is_some() => acc = N::F(f + b as f64),
            (a, n) => {
                acc = match (settle(a, c, fast), n) {
                    (N::I(x), Some(N::I(y))) if x.checked_add(y).is_some() => N::I(x + y),
                    (a, Some(b)) => N::F(to_f(a)? + to_f(b)?),
                    (a, None) => {
                        let t = if matches!(a, N::F(_)) { "float" } else { "int" };
                        return Err(format!("{ADD_TYPES} '{t}' and '{}'", type_name(v)));
                    }
                };
                fast = fast && matches!((a, acc), (N::I(_), N::F(_)));
            }
        }
    }
    Ok(settle(acc, c, fast))
}

/// `list.sort` on float keys as CPython sorts a list under 64 items: the first natural run
/// (a strictly descending one reversed), then binary insertion, comparing with `<` only.
fn sort_by_key(v: &mut Vec<(f64, Value)>) {
    let n = v.len();
    let mut run = n.min(2);
    if n > 1 && v[1].0 < v[0].0 {
        while run < n && v[run].0 < v[run - 1].0 {
            run += 1;
        }
        v[..run].reverse();
    } else {
        while run < n && v[run].0.partial_cmp(&v[run - 1].0) != Some(Less) {
            run += 1;
        }
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + (r - l) / 2;
            if v[start].0 < v[p].0 {
                r = p
            } else {
                l = p + 1
            }
        }
        let item = v.remove(start);
        v.insert(l, item);
    }
}

/// Port of `histogram_of`.
pub fn histogram_of(surface: Option<Value>, measure: String) -> Result<Option<Value>, String> {
    let sub = |m: &Value, k: &str| at(m, k).map(|v| if is_mapping(&v) { v } else { json!({}) });
    let surface = surface.filter(truthy).unwrap_or(json!({}));
    let md = at(
        &sub(&sub(&surface, "quality_fields")?, "metrics")?,
        &measure,
    )?;
    let sp = if is_mapping(&md) {
        at(&md, "spread")?
    } else {
        Value::Null
    };
    if !is_mapping(&sp) {
        return Ok(None);
    }
    let (edges, counts) = (items(&at(&sp, "edges")?)?, items(&at(&sp, "counts")?)?);
    let past = match at(&sp, "past_counts")? {
        p if truthy(&p) => iterate(&p)?,
        _ => vec![json!(0); counts.len()],
    };
    if edges.len() != counts.len() + 1 {
        return Ok(None);
    }
    let lim_v = at(&md, "limit")?;
    let limit = num(&lim_v, false);
    let low = truthy(&at(&md, "low")?)
        || (edges.len() > 1 && number(&edges[0])? > number(&edges[edges.len() - 1])?);
    let best = num(&at(&md, "best")?, true);
    let mut bins = vec![];
    for (i, c) in counts.iter().enumerate() {
        let (a, b) = (number(&edges[i])?, number(&edges[i + 1])?);
        let (lo, hi) = (if b < a { b } else { a }, if b > a { b } else { a });
        let count = int(&py_int(c)?);
        let past = past.get(i).is_some_and(truthy);
        let band = band((lo + hi) / 2.0, limit, low, best, past)?;
        bins.push((
            lo,
            json!({"from": fl(lo), "to": fl(hi), "count": count, "band": band}),
        ));
    }
    sort_by_key(&mut bins);
    let n = match at(&sp, "n")? {
        n if truthy(&n) => whole(&py_int(&n)?),
        _ => int_n(py_sum(&counts)?)?,
    };
    let bins: Vec<Value> = bins.into_iter().map(|(_, b)| b).collect();
    let limit = if limit.is_some() { lim_v } else { Value::Null };
    Ok(Some(
        json!({"measure": measure, "limit": limit, "n": out_int(n), "bins": bins}),
    ))
}

// ------------------------------------------------------------------------------------- outputs
/// Port of `output_kind`. A mesh whose key says "export" is a mesh, as the table has it anyway.
pub fn output_kind(artifact_type: String, logical_key: String) -> Result<Option<String>, String> {
    let _ = logical_key;
    let kind = match artifact_type.as_str() {
        "mesh" | "repaired_cad" | "returned_cad" => "mesh",
        "mesh_bundle" => "bundle",
        "repair_report" | "signoff_report" => "report",
        "mesh_hints" => "settings",
        _ => return Ok(None),
    };
    Ok(Some(kind.into()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_capitalizes_sums_and_sorts_as_python() {
        let said = |v: f64| (format!("{v:.2}"), g(v, 3), g(v, 4));
        assert_eq!(said(0.125), ("0.12".into(), "0.125".into(), "0.125".into()));
        assert_eq!(
            said(-0.004),
            ("-0.00".into(), "-0.004".into(), "-0.004".into())
        );
        assert_eq!(
            said(9999.5),
            ("9999.50".into(), "1e+04".into(), "1e+04".into())
        );
        assert!(matches!(py_sum(&vec![json!(0.1); 10]), Ok(N::F(f)) if f == 1.0));
        let mut v: Vec<(f64, Value)> = [3.0, 1.0, f64::NAN, 2.0, 0.5]
            .map(|x| (x, Value::Null))
            .to_vec();
        sort_by_key(&mut v);
        assert_eq!(
            format!("{:?}", v.iter().map(|p| p.0).collect::<Vec<_>>()),
            "[0.5, 1.0, 2.0, 3.0, NaN]"
        );
    }
}
