//! The Rust port of `src/meshpipeline/application/card_older.py`: a stored card record as today's card, whatever an older
//! version wrote - a row since removed or renamed, one with a field missing, a length in another unit, a shape nobody
//! writes now - with every value that still means something; what nothing takes now is said on the card. It also ports
//! what it needs of the shapes it checks against: `card_details.read` (each stored command checked as
//! contracts/workspace.FormDetailItem) and contracts/workspace.CardForm, as pydantic's lax mode judges them (yes or no:
//! `form` answers None for a form that fails). Values arrive as the bindings send Python's (`serde_json::Value` plus `$`
//! markers); the logging calls are not ported (a side effect only).

#![forbid(unsafe_code)]

use card_details_rs::port::{fields, item_of, lines_in};
use card_form_edit_rs::port::{
    ABOVE, LIMITS, PLACED, R, ROWS_WERE, SETTINGS, among, clean, finish_in, fit, found, fv, int_of,
    limit, num, options_of, outputs, own_range, page, place, placed, range_of, row_for, row_id,
    said_value, set_pair, setting, where_key,
};
use card_rules_rs::port::{APPROVED, KIND_WORDS, STARTING, WAITING, WITHDRAWN, card_title};
use controls_rs::port::{is_dict, pick};
use display_names_rs::port::capitalize;
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::g;
use num_bigint::BigInt;
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of};
use turn_rs::port::{equal, int, py_int, py_str};
use user_notes_rs::port::py::{get, is, subscript};
use vocabulary_rs::port::truthy;

type Pairs = Vec<(Value, Value)>;

/// `UNREAD`: a card's plan is from an older version and cannot be read.
pub const UNREAD: &str = "unread";
/// `_IN_MM`: millimetres in one of a length's other units.
const IN_MM: [(&str, f64); 4] = [("mm", 1.0), ("cm", 10.0), ("m", 1000.0), ("in", 25.4)];
/// `_LENGTHS`: the words a far field's body lengths were kept under (each is "body lengths" now).
const LENGTHS: [&str; 2] = ["lengths", "body lengths"];
/// contracts/workspace.FormOp: a form row's operator.
const FORM_OPS: [&str; 6] = ["<=", ">=", "<", ">", "==", "~"];

// ------------------------------------------------------------------------------------------------
// Python's values

/// A dict's items (`v` is one).
fn pairs(v: &Value) -> Pairs {
    items_of(v).unwrap_or_default()
}

/// `_dict(v)`: the dict, else `{}`.
fn as_dict(v: &Value) -> Value {
    pick(is_dict(v), v.clone(), json!({}))
}

/// `_list(v)`: the items of a list or tuple, else none.
fn as_list(v: &Value) -> R<Vec<Value>> {
    let listed = matches!(type_name(v), "list" | "tuple");
    Ok(if listed { iterate(v)? } else { Vec::new() })
}

/// `_dicts(v)`.
fn dicts(v: &Value) -> R<Vec<Value>> {
    Ok(as_list(v)?.into_iter().filter(is_dict).collect())
}

/// The rows among `_dicts(v)` whose `key` is a str, each with its key.
fn keyed(v: &Value) -> R<Vec<(String, Value)>> {
    let mut out = Vec::new();
    for r in dicts(v)? {
        if let Value::String(k) = get(&r, "key")? {
            out.push((k, r));
        }
    }
    Ok(out)
}

/// `[str(x) for x in _list(v)]`.
fn strings(v: &Value) -> R<Vec<String>> {
    as_list(v)?.iter().map(py_str).collect()
}

/// `d[key] = x` on a dict's items.
fn put(d: &mut Pairs, key: &str, x: Value) -> R<()> {
    set_pair(d, &json!(key), x)
}

/// `str(v.get(key) or default)`.
fn text_or(v: &Value, key: &str, default: &Value) -> R<String> {
    let got = get(v, key)?;
    py_str(pick(truthy(&got), &got, default))
}

/// `str(v.get(key) or "")`.
fn text_at(v: &Value, key: &str) -> R<String> {
    text_or(v, key, &json!(""))
}

/// `bool(r.get(key, default))`.
fn flag(r: &Value, key: &str, default: bool) -> R<bool> {
    Ok(found(r, key)?.map_or(default, |v| truthy(&v)))
}

/// `CF._num(v.get(key))`, None for 0 too when `nonzero` (`... or ...`).
fn num_at(v: &Value, key: &str, nonzero: bool) -> R<Option<f64>> {
    Ok(num(&get(v, key)?)?.filter(|x| !nonzero || *x != 0.0))
}

/// A float as the bindings carry it, or Python's int of it (`int(n)`).
fn number(n: f64, whole: bool) -> R<Value> {
    if whole { int_of(n) } else { Ok(fv(n)) }
}

/// `isinstance(v, bool | int | float | str)`.
fn scalar(v: &Value) -> bool {
    matches!(type_name(v), "bool" | "int" | "float" | "str")
}

// ------------------------------------------------------------------------------------------------
// the card

/// `card`: the stored card as today's; Null for a kind of card there is no more.
fn card_of(row: &Value) -> R<Value> {
    let kind = get(row, "kind")?;
    hashable(&kind)?;
    let known = |k: &&str| KIND_WORDS.iter().any(|(w, _)| w == k);
    let Some(kind) = kind.as_str().filter(known) else {
        return Ok(Value::Null);
    };
    let mut out = pairs(row);
    put(&mut out, "id", json!(py_str(&get(row, "id")?)?))?;
    let rev = num_at(row, "revision", true)?.map_or(Ok(BigInt::from(1)), |x| py_int(&fv(x)))?;
    put(&mut out, "revision", int(&rev.max(BigInt::from(1))))?;
    let state = get(row, "state")?;
    if !matches!(
        state.as_str(),
        Some(WAITING | STARTING | APPROVED | WITHDRAWN)
    ) {
        put(&mut out, "state", json!(WITHDRAWN))?;
    }
    let mut rows = Vec::new();
    for r in as_list(&get(row, "rows")?)? {
        if let [a, b, ..] = &as_list(&r)?[..] {
            rows.push(json!([py_str(a)?, py_str(b)?]));
        }
    }
    put(&mut out, "rows", Value::Array(rows))?;
    let (title, head) = (get(row, "title")?, card_title(kind, &Value::Null)?);
    put(
        &mut out,
        "title",
        json!(pick(truthy(&title), py_str(&title)?, head)),
    )?;
    for key in ["at", "pressed_at", "approved_at"] {
        if key == "at" || found(row, key)?.is_some() {
            put(&mut out, key, fv(num_at(row, key, true)?.unwrap_or(0.0)))?;
        }
    }
    for key in ["data", "started", "repair", "part"] {
        let v = get(row, key)?;
        if !v.is_null() && !is_dict(&v) {
            put(&mut out, key, Value::Null)?;
        }
    }
    for key in ["job_id", "study_id"] {
        let started = get(&dict_value(out.clone()), "started")?;
        if truthy(&started) && !get(&started, key)?.is_null() {
            let (mut s, id) = (pairs(&started), subscript(&started, &json!(key))?);
            put(&mut s, key, json!(py_str(&id)?))?;
            put(&mut out, "started", dict_value(s))?;
        }
    }
    let r = get(row, "ref")?;
    if !matches!(type_name(&r), "int" | "bool" | "str" | "NoneType") {
        put(&mut out, "ref", json!(py_str(&r)?))?;
    }
    let was = get(row, "form")?;
    if !was.is_null() {
        let got = form_of(&was, kind);
        let unread = got.is_null() && truthy(&was) && kind == "plan";
        put(&mut out, "form", got)?;
        if unread {
            put(&mut out, UNREAD, json!(true))?;
        }
    }
    Ok(dict_value(out))
}

/// `form`: the stored form as today's, Null when there is none or it cannot be read (whatever fails).
fn form_of(was: &Value, kind: &str) -> Value {
    let got = || -> R<Value> {
        let got = if kind == "plan" {
            plan(was)?
        } else {
            other(was)?
        };
        let mut sent = pairs(&page(&got)?);
        put(&mut sent, "revision", json!(1))?;
        Ok(pick(shape("CardForm", &dict_value(sent)), got, Value::Null))
    };
    if truthy(was) {
        got().unwrap_or_default()
    } else {
        Value::Null
    }
}

// ------------------------------------------------------------------------------------------------
// a plan's form

/// `_plan`.
fn plan(was: &Value) -> R<Value> {
    let rows = keyed(&get(was, "settings")?)?;
    let engine = match rows.iter().find(|(k, _)| k == "mesher") {
        Some((_, r)) => get(r, "value")?,
        None => Value::Null,
    };
    let mut goal = goal_of(&get(was, "goal")?)?;
    // (CAT.ENGINES' purposes: those whose meshers it is among)
    let offers = |purpose: &str, flow: &str| {
        let all = options_of("mesher", purpose, flow);
        all.iter().any(|o| equal(&o["value"], &engine))
    };
    let mut purposes = vec!["fea", "cfd"];
    purposes.retain(|p| offers(p, ""));
    if let [p] = purposes[..]
        && !is(&get(&dict_value(goal.clone()), "analysis")?, p)
    {
        put(&mut goal, "analysis", json!(p))?;
    }
    let goal = dict_value(goal);
    let (purpose, flow) = (text_at(&goal, "analysis")?, text_at(&goal, "flow")?);
    if !offers(&purpose, &flow) {
        return Err("ValueError: no mesher there is now makes this plan's mesh".into());
    }
    let mut said = strings(&get(was, "earlier")?)?;
    let settings = rows_of(&rows, &goal, &mut said)?;
    let limits = limits_of(&get(was, "limits")?, &mut said)?;
    let other = as_dict(&get(was, "other")?);
    let mut got = Pairs::new();
    for k in ["version", "add_local_size"] {
        if let Some(v) = found(was, k)? {
            put(&mut got, k, v)?;
        }
    }
    let mut places = Pairs::new();
    for r in &settings {
        let wh = get(r, "where")?;
        if truthy(&wh) {
            let at = json!(text_at(r, "place")?);
            set_pair(&mut places, &json!(where_key(&wh)?), at)?;
        }
    }
    for (k, v) in pairs(&as_dict(&get(was, "places")?)) {
        set_pair(&mut places, &json!(py_str(&k)?), json!(py_str(&v)?))?;
    }
    let commands = get(was, "commands")?;
    let commands = (!commands.is_null()).then(|| read(&commands));
    let engine = engine.as_str().unwrap_or_default();
    let mut aside = Vec::new();
    let more = json!({"version": 1, "goal": goal, "settings": settings, "limits": limits, "variables": [],
        "places": dict_value(places), "commands": commands, "about": about_of(&get(was, "about")?)?,
        "order": strings(&get(was, "order")?)?, "outputs": outputs_of(engine, &get(was, "outputs")?)?,
        "other": {"settings": rows_of(&keyed(&get(&other, "settings")?)?, &goal, &mut aside)?,
                  "limits": limits_of(&get(&other, "limits")?, &mut aside)?}});
    for (k, v) in pairs(&more) {
        set_pair(&mut got, &k, v)?;
    }
    if !said.is_empty() {
        let once: serde_json::Map<String, Value> =
            said.into_iter().map(|s| (s, Value::Null)).collect();
        put(&mut got, "earlier", json!(once.keys().collect::<Vec<_>>()))?;
    }
    let mut got = dict_value(got);
    fit(&mut got)?;
    Ok(got)
}

/// `_about`.
fn about_of(was: &Value) -> R<Value> {
    let was = as_dict(was);
    let mut out = Pairs::new();
    for k in ["parts", "names"] {
        let mut d = Pairs::new();
        for (a, b) in pairs(&as_dict(&get(&was, k)?)) {
            set_pair(&mut d, &json!(py_str(&a)?), json!(py_str(&b)?))?;
        }
        put(&mut out, k, dict_value(d))?;
    }
    let mut meets = Vec::new();
    for p in as_list(&get(&was, "meets")?)? {
        if p.is_array() && iterate(&p)?.len() == 2 {
            meets.push(json!(strings(&p)?));
        }
    }
    put(&mut out, "meets", Value::Array(meets))?;
    Ok(dict_value(out))
}

/// `_rows`: today's rows of these, one of each; what has no row now, or no value, is said.
fn rows_of(was: &[(String, Value)], goal: &Value, said: &mut Vec<String>) -> R<Vec<Value>> {
    let mut keyed: Vec<&(String, Value)> = was.iter().collect();
    let under = keyed.iter().any(|(k, _)| k == ROWS_WERE.0);
    keyed.sort_by_key(|(k, _)| k == ROWS_WERE.0);
    let mut out = Pairs::new();
    for (k, r) in keyed {
        let older = k == ROWS_WERE.0;
        let key = pick(older, ROWS_WERE.1, k.as_str());
        if key.starts_with("part.") {
            continue;
        }
        let Some(mut row) = row_of(r, key, goal)? else {
            said.push(words(r)?);
            continue;
        };
        if key == ROWS_WERE.1 && is(&get(r, "label")?, ABOVE) && !under {
            row["label"] = json!(ABOVE);
        }
        let at = row_id(&json!(key), &get(&row, "where")?)?;
        if older && let Some((_, was)) = out.iter().find(|(k, _)| equal(k, &at)) {
            if !(equal(&row["value"], &was["value"]) && equal(&row["unit"], &was["unit"])) {
                said.push(words(r)?);
            }
            continue;
        }
        set_pair(&mut out, &at, row)?;
    }
    Ok(out.into_iter().map(|(_, r)| r).collect())
}

/// `_row`: today's row of an older one, None when it has no row now or no value that still means something.
fn row_of(r: &Value, key: &str, goal: &Value) -> R<Option<Value>> {
    let Some([_, _, _, _, _, unit, code]) = row_for::<7>(SETTINGS, key) else {
        return Ok(None);
    };
    let (rng, mut unit, placed_here) = (range_of(code), unit.to_owned(), among(PLACED, key));
    let mut wh = Value::Null;
    if placed_here {
        let w = get(r, "where")?;
        let all = if w.is_array() { iterate(&w)? } else { vec![w] };
        let kept: Vec<Value> = all
            .into_iter()
            .filter(|w| (w.is_string() || is_dict(w)) && truthy(w))
            .collect();
        wh = pick(kept.is_empty(), json!(["all"]), Value::Array(kept));
    }
    let cfd = is(&get(goal, "analysis")?, "cfd");
    let editable = flag(r, "editable", !(key == "elements.kind" && cfd))?;
    let given = get(r, "value")?;
    let (value, allowed) = match &rng {
        None => {
            let purpose = text_or(goal, "analysis", &json!("fea"))?;
            let options = options_of(key, &purpose, &text_at(goal, "flow")?);
            let (mut said, mut value) = (None, None);
            for o in &options {
                if equal(&o["value"], &given)
                    || py_str(&o["value"])? == *said.get_or_insert(py_str(&given)?)
                {
                    value = Some(o["value"].clone());
                    break;
                }
            }
            if value.is_none() && editable {
                return Ok(None);
            }
            let value = value.unwrap_or(given);
            if !scalar(&value) {
                return Ok(None);
            }
            (value, editable.then_some(options))
        }
        Some(rng) => {
            let Some(mut n) = num(&given)? else {
                return Ok(None);
            };
            if n <= 0.0 && equal(&get(rng, "gt")?, &json!(0)) {
                return Ok(None);
            }
            let own = text_or(r, "unit", &json!(unit))?;
            if key.starts_with("domain.") && LENGTHS.contains(&own.as_str()) {
                unit = LENGTHS[1].to_owned();
            } else if own != unit {
                let Some((_, mm)) = IN_MM.iter().find(|(w, _)| *w == own && unit == "mm") else {
                    return Ok(None);
                };
                n = g(n * mm, 9).parse().unwrap_or(f64::NAN);
            }
            (number(n, truthy(&get(rng, "whole")?))?, None)
        }
    };
    let mut row = setting(key, &value, editable)?;
    row["unit"] = json!(unit);
    if let (Some(options), Value::Object(m)) = (allowed, &mut row) {
        m.insert("allowed".into(), Value::Array(options));
    }
    let own = if placed_here {
        text_at(r, "place")?
    } else {
        String::new()
    };
    let at = match (placed_here, own.is_empty()) {
        (true, true) => place(&wh, &Value::Null)?,
        _ => json!(own),
    };
    let removable = key == "size.local" && flag(r, "removable", true)?;
    let mut row = pairs(&placed(row, &wh, &at, removable)?);
    let mut one = Pairs::new();
    for (k, v) in pairs(&as_dict(&get(r, "lengths_mm")?)) {
        if ["x", "y", "z"].iter().any(|w| is(&k, w))
            && let Some(n) = num(&v)?.filter(|n| *n != 0.0)
        {
            set_pair(&mut one, &k, fv(n))?;
        }
    }
    if !one.is_empty() && unit != "mm" {
        put(&mut row, "lengths_mm", dict_value(one))?;
    }
    Ok(Some(dict_value(row)))
}

/// `_limits`: today's limits of these, one of each metric; one there is no more is said.
fn limits_of(was: &Value, said: &mut Vec<String>) -> R<Vec<Value>> {
    let mut out = Pairs::new();
    for r in dicts(was)? {
        let (metric, n) = (text_at(&r, "metric")?, num_at(&r, "value", false)?);
        match n.filter(|_| row_for::<4>(LIMITS, &metric).is_some()) {
            Some(n) => {
                let value = number(n, truthy(&get(&own_range(&metric), "whole")?))?;
                let lim = limit(&metric, &value, flag(&r, "removable", true)?, "", "", "");
                put(&mut out, &metric, lim)?;
            }
            None if !metric.is_empty() => {
                let mut r = pairs(&r);
                put(&mut r, "key", json!(metric))?;
                said.push(words(&dict_value(r))?);
            }
            None => {}
        }
    }
    Ok(out.into_iter().map(|(_, l)| l).collect())
}

/// `_outputs`: the files the mesher writes, each ticked as it was.
fn outputs_of(engine: &str, was: &Value) -> R<Vec<Value>> {
    let mut ticked = Pairs::new();
    for o in dicts(was)? {
        let t = get(&o, "ticked")?;
        if t.is_boolean() {
            set_pair(&mut ticked, &json!(py_str(&get(&o, "format")?)?), t)?;
        }
    }
    let mut out = Vec::new();
    for o in outputs(engine, &[])? {
        let t = match ticked.iter().find(|(k, _)| equal(k, &o["format"])) {
            Some((_, t)) if truthy(&o["editable"]) => t.clone(),
            _ => o["ticked"].clone(),
        };
        let mut o = pairs(&o);
        put(&mut o, "ticked", t)?;
        out.push(dict_value(o));
    }
    Ok(out)
}

/// `_words`: what an older row said, in its own words.
fn words(r: &Value) -> R<String> {
    let mut label = text_at(r, "label")?;
    if label.is_empty() {
        label = capitalize(&py_str(&subscript(r, &json!("key"))?)?.replace(['.', '_'], " "));
    }
    let value = get(r, "value")?;
    if !scalar(&value) {
        return Ok(label);
    }
    Ok(format!(
        "{label} {}",
        said_value(&value, &text_at(r, "unit")?)?
    ))
}

// ------------------------------------------------------------------------------------------------
// a study's or a family's

/// `_other`: a study's or a family's form, shown and changed only through Opus.
fn other(was: &Value) -> R<Value> {
    let mut limits = Vec::new();
    for r in dicts(&get(was, "limits")?)? {
        let n = num_at(&r, "value", false)?;
        let (named, op) = (truthy(&get(&r, "metric")?), get(&r, "op")?);
        if let Some(n) = n.filter(|_| named && FORM_OPS.iter().any(|o| is(&op, o))) {
            let metric = subscript(&r, &json!("metric"))?;
            let (label, unit) = (text_or(&r, "label", &metric)?, text_at(&r, "unit")?);
            let (removable, metric, op) = (
                flag(&r, "removable", false)?,
                py_str(&metric)?,
                py_str(&op)?,
            );
            limits.push(limit(&metric, &fv(n), removable, &label, &op, &unit));
        }
    }
    let mut variables = Vec::new();
    for v in dicts(&get(was, "variables")?)? {
        let ends = [num_at(&v, "from", false)?, num_at(&v, "to", false)?];
        let count = num_at(&v, "count", true)?.map_or(Ok(Value::Null), int_of)?;
        let ([Some(lo), Some(hi)], true) = (ends, truthy(&get(&v, "name")?)) else {
            continue;
        };
        let name = subscript(&v, &json!("name"))?;
        let var = json!({"name": py_str(&name)?, "label": text_or(&v, "label", &name)?,
            "from": clean(&fv(lo)), "to": clean(&fv(hi)), "count": count,
            "unit": text_at(&v, "unit")?, "editable": flag(&v, "editable", false)?});
        variables.push(var);
    }
    let mut files = Vec::new();
    for o in dicts(&get(was, "outputs")?)? {
        if truthy(&get(&o, "format")?) {
            let format = subscript(&o, &json!("format"))?;
            let file = json!({"format": py_str(&format)?, "label": text_or(&o, "label", &format)?,
                "ticked": truthy(&get(&o, "ticked")?), "editable": flag(&o, "editable", false)?});
            files.push(file);
        }
    }
    let mut form = json!({"version": 1, "goal": dict_value(goal_of(&get(was, "goal")?)?), "settings": [],
        "limits": limits, "limit_choices": [], "add_local_size": false, "variables": variables, "outputs": files});
    finish_in(&mut form)?;
    Ok(form)
}

/// `_goal`: what the mesh is for, as today's form says it.
fn goal_of(was: &Value) -> R<Pairs> {
    let was = as_dict(was);
    let mut out = Pairs::new();
    let analysis = get(&was, "analysis")?;
    if is(&analysis, "fea") || is(&analysis, "cfd") {
        put(&mut out, "analysis", analysis)?;
    }
    put(&mut out, "text", json!(text_at(&was, "text")?))?;
    let flow = get(&was, "flow")?;
    if is(&flow, "external") || is(&flow, "internal") {
        put(&mut out, "flow", flow)?;
    }
    let aim = get(&was, "aim")?;
    if is_dict(&aim) && shape("FormGoal", &json!({"aim": aim})) {
        put(&mut out, "aim", aim)?;
    }
    Ok(out)
}

/// `card_details.read`: a stored card's commands that still read as commands.
fn read(was: &Value) -> Vec<Value> {
    let one = |c: &Value| -> R<bool> {
        let only = fields(subscript(c, &json!("op"))?)?;
        if !shape("FormDetailItem", &item_of(c, &json!({}), &only)?) {
            return Ok(false);
        }
        lines_in(std::slice::from_ref(c), &json!({}), None).map(|_| true)
    };
    let all = was.as_array().cloned().unwrap_or_default();
    all.into_iter()
        .filter(|c| one(c).unwrap_or(false))
        .collect()
}

// ------------------------------------------------------------------------------------------------
// contracts/workspace's shapes, as pydantic's lax mode judges a dict (yes or no)

/// Each shape: its fields, `name:type` (`!` after a required name, `/` between a field's alias and its name). Types:
/// `s` str, `i` int, `n` int | float, `b` bool, `v` FormValue, `d` dict, `1` Literal[1], `L(..)` a str Literal, `?T`
/// T | None, `[T]` list, `{K:T}` dict, `A|B` either, else a shape.
const SHAPES: &str = "\
CardForm version:1 revision:?i goal:?FormGoal settings:[FormSetting] details:[FormDetails] limits:[FormLimit] \
limit_choices:[FormLimitChoice] left_out:s add_local_size:b variables:[FormVariable] outputs:[FormOutput] saved:{s:?v|[?v]}
FormGoal analysis:?L(fea,cfd) text:s aim:?Aim flow:?L(external,internal)
Aim field!:s better!:L(high,low) tolerance:?n
FormRange gt:?n min:?n lt:?n max:?n whole:b
FormChoice value!:v label!:s
FormSetting id!:s stage!:s key!:s label!:s value!:?v unit:s editable:b allowed:?[FormChoice] range:?FormRange \
where:?[s|d] place:s removable:b lengths_mm:?{L(x,y,z):n}
FormDetailItem id!:s place:s where:[s|d] rows:[FormSetting] removable:b
FormDetails id!:s label!:s says:s items!:[FormDetailItem] others:[FormDetailItem] add:s
FormLimit id!:s metric!:s label!:s op!:L(<=,>=,<,>,==,~) value!:n unit:s removable:b
FormLimitChoice metric!:s label!:s op!:L(<=,>=,<,>,==,~) unit:s range:?FormRange
FormVariable id!:s name!:s label!:s from/from_!:n to!:n count:?i unit:s editable:b
FormOutput id!:s format!:s label!:s ticked!:b editable:b";

/// `ty` split at `sep` outside brackets.
fn split_top(ty: &str, sep: char) -> Vec<&str> {
    let (mut out, mut depth, mut from) = (Vec::new(), 0i32, 0);
    for (i, c) in ty.char_indices() {
        depth += i32::from("[{(".contains(c)) - i32::from("]})".contains(c));
        if c == sep && depth == 0 {
            out.push(&ty[from..i]);
            from = i + 1;
        }
    }
    out.push(&ty[from..]);
    out
}

/// Whether `v` validates as the dict of shape `name`: no field outside it, every required one there, each valid.
fn shape(name: &str, v: &Value) -> bool {
    let line = SHAPES.lines().find(|l| l.split(' ').next() == Some(name));
    let (Some(line), Some(given)) = (line, items_of(v)) else {
        return false;
    };
    let mut specs = Vec::new();
    for f in line.split(' ').skip(1) {
        let (n, ty) = f.split_once(':').unwrap_or_default();
        specs.push((
            n.trim_end_matches('!').split('/').collect::<Vec<_>>(),
            n.ends_with('!'),
            ty,
        ));
    }
    let named = |k: &Value, names: &[&str]| names.iter().any(|n| is(k, n));
    let field = |(names, required, ty): &(Vec<&str>, bool, &str)| {
        let here: Vec<_> = given.iter().filter(|(k, _)| named(k, names)).collect();
        match here[..] {
            [] => !required,
            [(_, x)] => check(ty, x),
            _ => false,
        }
    };
    let known = |k: &Value| specs.iter().any(|(names, _, _)| named(k, names));
    given.iter().all(|(k, _)| known(k)) && specs.iter().all(field)
}

/// Whether `v` validates as type `ty` (see [`SHAPES`]).
fn check(ty: &str, v: &Value) -> bool {
    let either = split_top(ty, '|');
    let inner = |open: char, close: char| ty.strip_prefix(open).and_then(|t| t.strip_suffix(close));
    if either.len() > 1 {
        either.iter().any(|t| check(t, v))
    } else if let Some(t) = ty.strip_prefix('?') {
        v.is_null() || check(t, v)
    } else if let Some(t) = inner('[', ']') {
        let listed = matches!(type_name(v), "list" | "tuple" | "set" | "frozenset");
        listed && iterate(v).is_ok_and(|all| all.iter().all(|x| check(t, x)))
    } else if let Some(t) = inner('{', '}') {
        let (k, t) = t.split_once(':').unwrap_or_default();
        items_of(v).is_some_and(|all| all.iter().all(|(a, b)| check(k, a) && check(t, b)))
    } else if let Some(words) = ty.strip_prefix("L(").and_then(|t| t.strip_suffix(')')) {
        words.split(',').any(|w| is(v, w))
    } else {
        let number = matches!(type_name(v), "int" | "float" | "bool");
        match ty {
            "s" => text(v).is_some(),
            "i" => {
                number
                    && (type_name(v) != "float"
                        || v.as_f64().is_none_or(|x| x.fract() == 0.0) && py_int(v).is_ok())
                    || text(v).is_some_and(|t| int_text(&t))
            }
            "n" => number || text(v).is_some_and(|t| float_text(&t)),
            "b" => pick(
                number,
                equal(v, &json!(0)) || equal(v, &json!(1)),
                text(v).is_some_and(|t| yes_no(&t)),
            ),
            "v" => number || text(v).is_some(),
            "d" => is_dict(v),
            "1" => number && equal(v, &json!(1)),
            _ => shape(ty, v),
        }
    }
}

/// A str as pydantic reads one: a str, or bytes of UTF-8.
fn text(v: &Value) -> Option<String> {
    if let Value::String(s) = v {
        return Some(s.clone());
    }
    let held = v
        .get("$bytes")
        .filter(|_| items_of(v).is_none())?
        .as_array()?;
    let bytes: Option<Vec<u8>> = held
        .iter()
        .map(|b| u8::try_from(b.as_u64()?).ok())
        .collect();
    String::from_utf8(bytes?).ok()
}

/// Single underscores between a number's characters, none first or last, taken out.
fn unscored(t: &str) -> Option<String> {
    (!t.starts_with('_') && !t.ends_with('_') && !t.contains("__")).then(|| t.replace('_', ""))
}

/// An int's text as pydantic reads it: spaces around, a sign, digits with underscores, a `.0...` after them.
fn int_text(t: &str) -> bool {
    let t = t.trim();
    let n = match t.split_once('.') {
        Some((n, z)) if z.chars().all(|c| c == '0') => n,
        Some(_) => return false,
        None => t,
    };
    let n = n.strip_prefix(['+', '-']).unwrap_or(n);
    unscored(n).is_some_and(|n| !n.is_empty() && n.chars().all(|c| c.is_ascii_digit()))
}

/// A float's text as pydantic reads it: spaces around it or underscores in it (not both), or an int's text.
fn float_text(t: &str) -> bool {
    t.trim().parse::<f64>().is_ok()
        || int_text(t)
        || unscored(t).is_some_and(|t| t.parse::<f64>().is_ok())
}

/// The words pydantic takes for a bool.
fn yes_no(t: &str) -> bool {
    let all = [
        "0", "off", "f", "false", "n", "no", "1", "on", "t", "true", "y", "yes",
    ];
    all.contains(&t.to_lowercase().as_str())
}

// ================================================================================================
// the exports

/// Port of `card` (`src/meshpipeline/application/card_older.py:29`).
pub fn card(row: Value) -> Result<Option<Value>, String> {
    let _call = call();
    answer(unlone(row).and_then(|r| card_of(&r))).map(|v| (!v.is_null()).then_some(v))
}

/// Port of `form` (`src/meshpipeline/application/card_older.py:60`).
pub fn form(was: Value, kind: Value) -> Result<Option<Value>, String> {
    let _call = call();
    let got = unlone(was).map(|w| form_of(&w, kind.as_str().unwrap_or_default()));
    answer(got).map(|v| (!v.is_null()).then_some(v))
}
