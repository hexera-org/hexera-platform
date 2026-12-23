//! The Rust port of `src/meshpipeline/application/card_rules.py`: the live card's rules over one card record - its
//! kind words and mark, its repair choice, the card as the page draws it, what Opus is told of it, and what each step
//! on the record (put up, withdraw, repair, claim, start, not start) makes of the card as read.
//!
//! A lone surrogate (a chat text cut mid-emoji) travels inside the port as turn-rs's `carry` carries it and goes back
//! as Python's own on the way out. The helpers marked `pub` are shared with card-view-rs.

#![forbid(unsafe_code)]

use card_form_edit_rs::port::or_dict;
use controls_rs::port::{no_attr, pick};
use display_names_rs::port::{lower, title_case};
use ground_plane_rs::port::type_name;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use turn_rs::port::carry::unlone;
use turn_rs::port::dicts::{dict_value, hashable, iterate, py_dict};
use turn_rs::port::{at_or, dumps_sorted, equal, py_int};
use vocabulary_rs::port::truthy;

pub use user_notes_rs::port::py::*;

/// Where a card stands, what a press found, the repair choices.
pub const WAITING: &str = "waiting";
pub const STARTING: &str = "starting";
pub const APPROVED: &str = "approved";
pub const WITHDRAWN: &str = "withdrawn";
pub const STARTING_S: f64 = 120.0;
pub const BUTTON: &str = "Proceed";
pub const DIRECT: &str = "direct";
pub const REPAIR: &str = "repair";
pub const OK: &str = "ok";
pub const AGAIN: &str = "again";
pub const OLD: &str = "old";
pub const BUSY: &str = "busy";
pub const NONE: &str = "none";
pub const LOCKED: &str = "locked";
pub const OF_DELIVERED: &str = "of_delivered";
/// `KIND_WORDS`: every card's title starts with its kind's words.
pub const KIND_WORDS: [(&str, &str); 5] = [
    ("plan", "Single mesh"),
    ("family", "Mesh family"),
    ("study", "Study"),
    ("version", "Version"),
    ("change", "Change"),
];
/// `REPAIR_LOCKED`: the kinds whose repair is shown as text only, and why.
pub const REPAIR_LOCKED: [(&str, &str); 4] = [
    ("version", "A version saves a mesh that is already built."),
    (
        "change",
        "A change re-meshes the delivered mesh's part as it was meshed.",
    ),
    ("study", "Study builds mesh the file as uploaded."),
    (
        "family",
        "The family's meshes are built from the file as uploaded.",
    ),
];
const NOT_TYPED: &str = "not typed by the user";
/// What a card coming back for the next run leaves behind (again_step).
const GONE: [&str; 4] = ["started", "approved_at", "pressed_at", "repair_next"];
const NOBODY_TYPED: &str = "[Nobody typed this";

/// `int(v.get("revision") or 1) + 1`, as the bindings carry an int.
fn next_revision(row: &Value) -> R<Value> {
    Ok(turn_rs::port::int(
        &(int_or(&get(row, "revision")?, 1)? + 1),
    ))
}

/// `kind in REPAIR_LOCKED` (a dict: the kind must hash).
pub fn locked_kind(kind: &Value) -> R<bool> {
    hashable(kind)?;
    Ok(REPAIR_LOCKED.iter().any(|(k, _)| is(kind, k)))
}

/// `REPAIR_LOCKED.get(str(kind), "")`.
pub fn locked_words(kind: &Value) -> R<&'static str> {
    let kind = text(kind)?;
    Ok(REPAIR_LOCKED
        .iter()
        .find(|(k, _)| *k == kind)
        .map_or("", |(_, w)| w))
}

/// `finger(*what)`: the first 20 hex digits of the SHA-256 of `json.dumps(what, sort_keys=True, default=str)`.
pub fn mark(what: &[Value]) -> R<String> {
    let digest = Sha256::digest(dumps_sorted(&Value::Array(what.to_vec()), true)?.as_bytes());
    Ok(digest.iter().take(10).map(|b| format!("{b:02x}")).collect())
}

// ------------------------------------------------------------------------------------------------
// the rules

/// `title(kind, rest)`.
pub fn card_title(kind: &str, rest: &Value) -> R<String> {
    let head = KIND_WORDS
        .iter()
        .find(|(k, _)| *k == kind)
        .map_or(title_case(kind), |(_, w)| (*w).to_owned());
    let rest = text_or(rest)?;
    Ok(match strip(&rest) {
        "" => head,
        rest => format!("{head} · {rest}"),
    })
}

/// `str(v.get("title") or title(str(v.get("kind"))))`.
fn title_of(v: &Value) -> R<String> {
    let t = get(v, "title")?;
    if truthy(&t) {
        text(&t)
    } else {
        card_title(&text(&get(v, "kind")?)?, &json!(""))
    }
}

/// `repair_of(row)`, as its three values.
pub fn repair_kept(row: &Value) -> R<(Value, String, String)> {
    let held = if truthy(row) {
        get(row, "repair")?
    } else {
        Value::Null
    };
    let got = dict_value(py_dict(&Some(held))?);
    let choice = get(&got, "choice")?;
    let choice = if is(&choice, DIRECT) || is(&choice, REPAIR) {
        choice
    } else {
        json!(DIRECT)
    };
    Ok((
        choice,
        text_or(&get(&got, "why")?)?,
        text_or(&get(&got, "by")?)?,
    ))
}

fn repair_value(row: &Value) -> R<Value> {
    let (choice, why, by) = repair_kept(row)?;
    Ok(json!({"choice": choice, "why": why, "by": by}))
}

/// `repair_of(row)["choice"]`.
pub fn choice_of(row: &Value) -> R<String> {
    text(&repair_kept(row)?.0)
}

/// `_same(row, kind, ref)`.
fn same(row: &Value, kind: &Value, r#ref: &Value) -> R<bool> {
    Ok(truthy(row)
        && equal(&get(row, "kind")?, kind)
        && text_or(&get(row, "ref")?)? == text_or(r#ref)?)
}

/// `shown(row, missing=, missing_row=, suggest=)`.
pub fn shown_card(
    row: &Value,
    missing: &Value,
    missing_row: &Value,
    said: (&Value, &Value),
    suggest: &Value,
) -> R<Value> {
    if row.is_null() || is(&get(row, "state")?, WITHDRAWN) {
        return Ok(Value::Null);
    }
    let approved = is(&get(row, "state")?, APPROVED);
    let (choice, why, _) = repair_kept(row)?;
    let locked = locked_words(&get(row, "kind")?)?;
    let suggested = truthy(&subscript(suggest, &json!(0))?) && locked.is_empty();
    let why = match (locked, why.as_str()) {
        ("", "") if suggested => text(&subscript(suggest, &json!(1))?)?,
        ("", _) => why,
        _ => locked.to_owned(),
    };
    let choice = pick(locked.is_empty(), choice, json!(DIRECT));
    let repair = json!({"choice": choice, "suggested": suggested, "why": why, "locked": !locked.is_empty() || approved});
    let (id, revision) = (
        text(&get(row, "id")?)?,
        turn_rs::port::int(&int_or(&get(row, "revision")?, 1)?),
    );
    let (kind, r#ref, title) = (get(row, "kind")?, get(row, "ref")?, title_of(row)?);
    let rows = each_or(&get(row, "rows")?)?;
    let started = if approved {
        let s = get(row, "started")?;
        json!({"job_id": at_or(&s, "job_id")?, "study_id": at_or(&s, "study_id")?})
    } else {
        Value::Null
    };
    let state = if approved { APPROVED } else { WAITING };
    let missing_now = if approved { json!("") } else { missing.clone() };
    let mut p = spread(
        &json!({"id": id, "revision": revision.clone(), "kind": kind, "ref": r#ref, "title": title, "rows": rows,
        "state": state, "can_approve": !approved && !truthy(missing), "missing": missing_now}),
    )?;
    if truthy(missing_row) && !approved {
        p.push((json!("missing_row"), missing_row.clone()));
    }
    let note = pick(approved || truthy(missing), json!(""), said.0.clone());
    let can_change = pick(approved, said.1.clone(), json!(false));
    p.extend(spread(
        &json!({"button": BUTTON, "note": note, "can_change": can_change, "started": started, "repair": repair}),
    )?);
    if truthy(&get(row, "form")?) {
        let form = card_form_edit_rs::port::page(&subscript(row, &json!("form"))?)?;
        p.push((
            json!("form"),
            with(&form, &[], vec![("revision", revision)])?,
        ));
    }
    Ok(dict_value(p))
}

/// `as_front(session_id, got)`.
fn front_of(session_id: &Value, got: &Value) -> R<Value> {
    if !truthy(got) || !get(got, "kind")?.is_string() {
        return Ok(Value::Null);
    }
    if truthy(&get(got, "id")?) {
        return Ok(got.clone());
    }
    let id = &mark(&[
        session_id.clone(),
        get(got, "kind")?,
        get(got, "ref")?,
        get(got, "at")?,
    ])?[..12];
    let mut p: Pairs = vec![
        (json!("id"), json!(format!("c_{id}"))),
        (json!("revision"), json!(1)),
        (json!("rows"), json!([])),
    ];
    for (k, x) in spread(got)? {
        match p
            .iter_mut()
            .find(|(have, _)| have.is_string() == k.is_string() && equal(have, &k))
        {
            Some(slot) => slot.1 = x,
            None => p.push((k, x)),
        }
    }
    Ok(dict_value(p))
}

/// `waits(row, kind, ref)`.
fn waits_on(row: &Value, kind: &Value, r#ref: &Value) -> R<bool> {
    if row.is_null() || !among(row, "state", &[WAITING, STARTING])? {
        return Ok(false);
    }
    if kind.is_null() {
        Ok(true)
    } else {
        same(row, kind, r#ref)
    }
}

/// `put_rows(rows)`.
fn rows_of(rows: &Value) -> R<Value> {
    let mut out = Vec::new();
    for r in each_or(rows)? {
        let items =
            iterate(&r).filter(|i| i.len() == 2 && matches!(type_name(&r), "list" | "tuple"));
        if let Some(items) = items {
            out.push(Value::Array(
                items
                    .iter()
                    .map(|x| Ok(json!(text(x)?)))
                    .collect::<R<_>>()?,
            ));
        }
    }
    Ok(Value::Array(out))
}

/// `put_same(prev, mark, repair)`.
fn same_as(prev: &Value, mark: &Value, repair: &Value) -> R<bool> {
    let same_repair = repair.is_null()
        || prev.is_null()
        || choice_of(prev)? == choice_of(&json!({ "repair": repair }))?;
    Ok(!prev.is_null()
        && is(&get(prev, "state")?, WAITING)
        && equal(&get(prev, "finger")?, mark)
        && same_repair
        && !truthy(&get(prev, "unread")?))
}

/// `put_refresh(prev, turn, data)`.
fn refreshed(prev: &Value, turn: &Value, data: &Value) -> R<Value> {
    let turn_new = truthy(turn) && !equal(&get(prev, "turn")?, turn);
    if !(turn_new || !data.is_null() && !equal(&get(prev, "data")?, data)) {
        return Ok(Value::Null);
    }
    let mut set = vec![(
        "turn",
        if truthy(turn) {
            turn.clone()
        } else {
            get(prev, "turn")?
        },
    )];
    if !data.is_null() {
        set.push(("data", data.clone()));
    }
    with(prev, &[], set)
}

/// `put_replaced(prev, kind, ref)`.
fn replaced(prev: &Value, kind: &Value, r#ref: &Value) -> R<Value> {
    let gone = !prev.is_null()
        && is(&get(prev, "state")?, WAITING)
        && !same(prev, kind, r#ref)?
        && !is(&get(prev, "kind")?, "plan");
    Ok(if gone { json!([prev]) } else { json!([]) })
}

/// `put_row(prev, kind, ref, card_title, rows, mark, turn=, data=, form=, repair=, what=, now=, new_id=, part=)`; `a`
/// holds the arguments after `prev` in that order.
fn row_put(prev: &Value, a: [Value; 13]) -> R<Value> {
    let [
        kind,
        r#ref,
        title,
        rows,
        mark,
        turn,
        data,
        form,
        repair,
        what,
        now,
        new_id,
        part,
    ] = a;
    let live = !prev.is_null() && among(prev, "state", &[WAITING, WITHDRAWN])?;
    let id = match live {
        true => spread(prev)?
            .into_iter()
            .find(|(k, _)| is(k, "id"))
            .map(|(_, x)| x)
            .ok_or("KeyError: 'id'")?,
        false => new_id,
    };
    let revision = if live { next_revision(prev)? } else { json!(1) };
    let data = dict_value(py_dict(&Some(data))?);
    let (form, part) = (dict_or_none(form)?, dict_or_none(part)?);
    let repair = match (repair.is_null(), live) {
        (false, _) => repair_value(&json!({ "repair": repair }))?,
        (true, true) => repair_value(prev)?,
        (true, false) => repair_value(&Value::Null)?,
    };
    let last_plan = match (is(&kind, "plan"), truthy(prev)) {
        (true, _) => what,
        (false, true) => Some(get(prev, "last_plan")?)
            .filter(truthy)
            .unwrap_or(json!("")),
        (false, false) => json!(""),
    };
    Ok(
        json!({"id": id, "revision": revision, "kind": kind, "ref": r#ref, "title": title, "rows": rows,
              "finger": mark, "state": WAITING, "at": now, "turn": turn, "data": data, "form": form,
              "part": part, "repair": repair, "last_plan": last_plan}),
    )
}

/// `dict(v) if v else None`.
fn dict_or_none(v: Value) -> R<Value> {
    Ok(if truthy(&v) {
        dict_value(py_dict(&Some(v))?)
    } else {
        Value::Null
    })
}

/// `(found, row, keep)` as Python's tuple.
fn step(found: &str, row: &Value, keep: bool) -> Value {
    json!({"$tuple": [found, row, keep]})
}

/// `str(row.get("id")) != str(card_id) or int(row.get("revision") or 0) != int(revision or 0)`.
fn other_card(row: &Value, card_id: &Value, revision: &Value) -> R<bool> {
    Ok(text(&get(row, "id")?)? != text(card_id)?
        || int_or(&get(row, "revision")?, 0)? != int_or(revision, 0)?)
}

/// `repair_set(row, card_id, revision, choice, why=, by=, now=)`.
fn repair_step(
    row: &Value,
    card_id: &Value,
    revision: &Value,
    choice: &Value,
    w: [Value; 3],
) -> R<Value> {
    let [why, by, now] = w;
    if row.is_null() || is(&get(row, "state")?, WITHDRAWN) {
        return Ok(step(NONE, &Value::Null, false));
    }
    let found = if !card_id.is_null() && other_card(row, card_id, revision)? {
        OLD
    } else if is(&get(row, "state")?, STARTING) {
        BUSY
    } else if !is(&get(row, "state")?, WAITING) {
        OLD
    } else if locked_kind(&get(row, "kind")?)? {
        LOCKED
    } else if is(choice, &choice_of(row)?) {
        OK
    } else {
        let repair = json!({"choice": choice, "why": text_or(&why)?, "by": text_or(&by)?});
        let new = with(
            row,
            &[],
            vec![
                ("revision", next_revision(row)?),
                ("at", now),
                ("repair", repair),
            ],
        )?;
        return Ok(step(OK, &new, true));
    };
    Ok(step(found, row, false))
}

/// `again_row(row, why, job_id=, now=)`.
fn back_again(row: &Value, why: &Value, job_id: &Value, now: Value) -> R<Value> {
    if row.is_null()
        || !is(&get(row, "state")?, APPROVED)
        || locked_kind(&get(row, "kind")?)?
        || choice_of(row)? != DIRECT
    {
        return Ok(Value::Null);
    }
    if truthy(job_id) && text_or(&at_or(&get(row, "started")?, "job_id")?)? != text(job_id)? {
        return Ok(Value::Null);
    }
    let repair = json!({"choice": REPAIR, "why": text_or(why)?, "by": "run"});
    let set = vec![
        ("state", json!(WAITING)),
        ("revision", next_revision(row)?),
        ("at", now),
        ("repair", repair),
    ];
    with(
        row,
        &["started", "approved_at", "pressed_at", "repair_next"],
        set,
    )
}

/// `hold_part_row(row, card_id, revision, part)`: the waiting card holding `part`, at its next revision when it held one.
fn holding(row: &Value, card_id: &Value, revision: &Value, part: Value) -> R<Value> {
    if !read_now(row, card_id, revision)? {
        return Ok(Value::Null);
    }
    let held = truthy(&get(&or_dict(Some(get(row, "part")?)), "analysis")?);
    let revision = turn_rs::port::int(&(py_int(revision)? + i32::from(held)));
    with(row, &[], vec![("part", part), ("revision", revision)])
}

/// The waiting card is the one read (its id, at this revision).
fn read_now(row: &Value, card_id: &Value, revision: &Value) -> R<bool> {
    Ok(!row.is_null()
        && is(&get(row, "state")?, WAITING)
        && equal(&get(row, "id")?, card_id)
        && int_or(&get(row, "revision")?, 0)? == py_int(revision)?)
}

/// `over_row(row, why)`: the started card keeping the repair its run is to end with.
fn over(row: &Value, why: &Value) -> R<Value> {
    if row.is_null() || !is(&get(row, "state")?, APPROVED) || locked_kind(&get(row, "kind")?)? {
        return Ok(Value::Null);
    }
    with(row, &[], vec![("repair_next", json!(text_or(why)?))])
}

/// `claim_step(row, card_id, revision, now)`.
fn claim_on(row: &Value, card_id: &Value, revision: &Value, now: Value) -> R<Value> {
    if row.is_null() || is(&get(row, "state")?, WITHDRAWN) {
        return Ok(step(NONE, &Value::Null, false));
    }
    let mine = !other_card(row, card_id, revision)?;
    if is(&get(row, "state")?, APPROVED) {
        return Ok(step(if mine { AGAIN } else { OLD }, row, false));
    }
    if !mine {
        return Ok(step(OLD, row, false));
    }
    if is(&get(row, "state")?, STARTING)
        && minus(&now, float_or0(&get(row, "pressed_at")?)?)? < STARTING_S
    {
        return Ok(step(BUSY, row, false));
    }
    Ok(step(
        OK,
        &with(
            row,
            &[],
            vec![("state", json!(STARTING)), ("pressed_at", now)],
        )?,
        true,
    ))
}

/// `started_row(row, card_id, what, now)`.
fn started_on(row: &Value, card_id: &Value, what: Value, now: Value) -> R<Value> {
    if row.is_null() || text(&get(row, "id")?)? != text(card_id)? {
        return Ok(json!({"$tuple": [row, false]}));
    }
    let set = vec![
        ("state", json!(APPROVED)),
        ("approved_at", now),
        ("started", dict_value(py_dict(&Some(what))?)),
    ];
    Ok(json!({"$tuple": [with(row, &[], set)?, true]}))
}

/// `unstarted(row, card_id)`.
fn waiting_again(row: &Value, card_id: &Value) -> R<Value> {
    if row.is_null()
        || text(&get(row, "id")?)? != text(card_id)?
        || !is(&get(row, "state")?, STARTING)
    {
        return Ok(Value::Null);
    }
    with(row, &["pressed_at"], vec![("state", json!(WAITING))])
}

/// `val(r.get("value"), str(r.get("unit") or ""))` of `_form_said`.
fn val(r: &Value) -> R<String> {
    let (v, unit) = (get(r, "value")?, text_or(&get(r, "unit")?)?);
    Ok(match v {
        Value::Bool(b) => (if b { "on" } else { "off" }).into(),
        _ => strip(&format!("{} {unit}", text(&v)?)).to_owned(),
    })
}

/// `_form_said(form)`.
fn form_said(form: &Value) -> R<String> {
    let mut rows = Vec::new();
    for r in each_or(&get(form, "settings")?)? {
        let label = text(&get(&r, "label")?)?;
        let place = get(&r, "place")?;
        let on = if truthy(&place) && !is(&place, "Whole part") {
            format!(" on {}", text(&place)?)
        } else {
            String::new()
        };
        rows.push(format!("{label}{on}: {}", val(&r)?));
    }
    for lim in each_or(&get(form, "limits")?)? {
        rows.push(format!(
            "{} {} {}",
            text(&get(&lim, "label")?)?,
            text(&get(&lim, "op")?)?,
            val(&lim)?
        ));
    }
    for d in each_or(&get(form, "details")?)? {
        rows.push(format!(
            "{}: {}",
            text(&get(&d, "label")?)?,
            text(&get(&d, "says")?)?
        ));
    }
    let mut files = Vec::new();
    for o in each_or(&get(form, "outputs")?)? {
        if truthy(&get(&o, "ticked")?) {
            files.push(text(&get(&o, "label")?)?);
        }
    }
    if !files.is_empty() {
        rows.push(format!("files: {}", files.join(", ")));
    }
    Ok(if rows.is_empty() {
        String::new()
    } else {
        format!(" On the card as saved: {}.", rows.join("; "))
    })
}

/// `said_of(row)`.
fn said_on(row: &Value) -> R<String> {
    if row.is_null() || is(&get(row, "state")?, WITHDRAWN) {
        return Ok(String::new());
    }
    let name = format!(
        "“{}” (revision {})",
        text(&get(row, "title")?)?,
        text(&get(row, "revision")?)?
    );
    if is(&get(row, "state")?, APPROVED) {
        return Ok(format!(
            "THE CARD: {name} was approved with its Proceed button and has started. The next plan is a new card."
        ));
    }
    let rows = pairs_of(&Some(get(row, "rows")?).filter(truthy).unwrap_or(json!([])))?;
    let rows = rows
        .iter()
        .map(|(a, b)| Ok(format!("{}: {}", text(a)?, text(b)?)))
        .collect::<R<Vec<_>>>()?
        .join("; ");
    let rows = if rows.is_empty() {
        rows
    } else {
        format!(". {rows}")
    };
    if truthy(&get(row, "unread")?) {
        let head = format!(
            "THE CARD IN FRONT, not started: {name}{rows}. It is from an older version and can't "
        );
        return Ok(head + "start as it is: make the plan again, as the user asked for it.");
    }
    let (choice, why, _) = repair_kept(row)?;
    let repair = if locked_kind(&get(row, "kind")?)? {
        String::new()
    } else {
        let how = if is(&choice, REPAIR) {
            "the CAD is repaired first"
        } else {
            "direct, the CAD is meshed as it is"
        };
        let why = if why.is_empty() {
            why
        } else {
            format!(" ({why})")
        };
        format!(
            " Repair: {how}{why}; the user changes it on the card, or in words through set_repair."
        )
    };
    let form = match truthy(&get(row, "form")?) && is(&get(row, "kind")?, "plan") {
        true => format!(
            " The user can change its settings, limits and files on the card and Save them: what they saved is set in \
             your commands (source from card) and told to you as THE USER SAVED THE CARD - keep it unless they take it \
             back.{}",
            form_said(&get(row, "form")?)?
        ),
        false => String::new(),
    };
    let head = format!(
        "THE CARD IN FRONT, not started: {name}{rows}.{repair}{form} It starts only when the user "
    );
    Ok(head
        + "presses Proceed on it. If this message says go in words, change nothing and answer in one short line that "
        + "Proceed on the card starts it. If it changes what should be built, change the card, and keep in the new "
        + "plan everything on it that the user has not taken back.")
}

/// `gaps_fact(found, said, row)`.
fn gaps(found: &Value, said: &Value, row: &Value) -> R<String> {
    if !truthy(found) {
        return Ok(String::new());
    }
    let picked = if !row.is_null() && among(row, "state", &[WAITING, STARTING])? {
        if locked_kind(&get(row, "kind")?)? || choice_of(row)? != DIRECT {
            return Ok(String::new());
        }
        "the card's repair choice is Mesh directly"
    } else {
        "a new card starts on Mesh directly"
    };
    let said = text(said)?;
    let head = format!(
        "GAPS IN THE CAD: {said} Now {picked} (the CAD meshed as it is). The mesher prepares tiny "
    );
    Ok(head
        + "edges, faces lying on each other and bodies that overlap by itself: for those alone say nothing of repair. "
        + "Gaps and open edges it cannot close: a build may be slow or fail because of them, and Repair CAD first is "
        + "the safer choice; if you have not said so in this chat yet, say it once, plainly, in one line of your "
        + "reply. It blocks nothing: the user decides on the card.")
}

/// `_norm(text)` of card_rule: the words as typed, for the quote check.
fn norm(v: &Value) -> R<String> {
    let t = lower(&text_or(v)?)
        .replace(['’', '‘'], "'")
        .replace(['“', '”'], "\"");
    Ok(words(&t)
        .trim_matches(|c: char| ".!?,;:\"' ".contains(c))
        .to_owned())
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `title` (`src/meshpipeline/application/card_rules.py:52`).
pub fn title(kind: String, rest: Option<Value>) -> Result<Value, String> {
    go((|| {
        Ok(json!(card_title(&kind, &arg_or(rest, json!(""))?)?))
    })())
}

/// Port of `repair_of` (`src/meshpipeline/application/card_rules.py:69`).
pub fn repair_of(row: Option<Value>) -> Result<Value, String> {
    go(arg(row).and_then(|r| repair_value(&r)))
}

/// Port of `shown` (`src/meshpipeline/application/card_rules.py:83`).
pub fn shown(
    row: Option<Value>,
    missing: Option<Value>,
    missing_row: Option<Value>,
    note: Option<Value>,
    changeable: Option<Value>,
    suggest: Option<Value>,
) -> Result<Value, String> {
    let no = json!({"$tuple": [false, ""]});
    go((|| {
        let (row, missing, missing_row) = (
            arg(row)?,
            arg_or(missing, json!(""))?,
            arg_or(missing_row, json!(""))?,
        );
        let said = (arg_or(note, json!(""))?, arg_or(changeable, json!(false))?);
        shown_card(
            &row,
            &missing,
            &missing_row,
            (&said.0, &said.1),
            &arg_or(suggest, no)?,
        )
    })())
}

/// Port of `finger_of` (`src/meshpipeline/application/card_rules.py:135`).
pub fn finger_of(what: Value) -> Result<Value, String> {
    let star = |w: &Value| {
        let kind = type_name(w);
        format!(
            "TypeError: meshpipeline.application.card_rules.finger() argument after * must be an iterable, not {kind}"
        )
    };
    go(unlone(what).and_then(|w| Ok(json!(mark(&iterate(&w).ok_or_else(|| star(&w))?)?))))
}

/// Port of `as_front` (`src/meshpipeline/application/card_rules.py:140`).
pub fn as_front(session_id: Value, got: Option<Value>) -> Result<Value, String> {
    go((|| front_of(&unlone(session_id)?, &arg(got)?))())
}

/// Port of `waits` (`src/meshpipeline/application/card_rules.py:152`).
pub fn waits(
    row: Option<Value>,
    kind: Option<Value>,
    r#ref: Option<Value>,
) -> Result<Value, String> {
    go((|| {
        Ok(json!(waits_on(&arg(row)?, &arg(kind)?, &arg(r#ref)?)?))
    })())
}

/// Port of `put_rows` (`src/meshpipeline/application/card_rules.py:157`).
pub fn put_rows(rows: Option<Value>) -> Result<Value, String> {
    go(arg_or(rows, json!({"$tuple": []})).and_then(|r| rows_of(&r)))
}

/// Port of `put_same` (`src/meshpipeline/application/card_rules.py:162`).
pub fn put_same(prev: Option<Value>, mark: Value, repair: Option<Value>) -> Result<Value, String> {
    go((|| {
        Ok(json!(same_as(&arg(prev)?, &unlone(mark)?, &arg(repair)?)?))
    })())
}

/// Port of `put_refresh` (`src/meshpipeline/application/card_rules.py:168`).
pub fn put_refresh(prev: Value, turn: Option<Value>, data: Option<Value>) -> Result<Value, String> {
    go((|| {
        refreshed(&unlone(prev)?, &arg_or(turn, json!(""))?, &arg(data)?)
    })())
}

/// Port of `put_replaced` (`src/meshpipeline/application/card_rules.py:175`).
pub fn put_replaced(prev: Option<Value>, kind: Value, r#ref: Value) -> Result<Value, String> {
    go((|| replaced(&arg(prev)?, &unlone(kind)?, &unlone(r#ref)?))())
}

/// Port of `put_row` (`src/meshpipeline/application/card_rules.py:181`).
#[expect(
    clippy::too_many_arguments,
    reason = "the original's parameters, one for one"
)]
pub fn put_row(
    prev: Option<Value>,
    kind: Value,
    r#ref: Value,
    card_title: Value,
    rows: Value,
    mark: Value,
    turn: Option<Value>,
    data: Option<Value>,
    form: Option<Value>,
    repair: Option<Value>,
    what: Option<Value>,
    now: Value,
    new_id: Value,
    part: Option<Value>,
) -> Result<Value, String> {
    let (turn, what) = (turn.or(Some(json!(""))), what.or(Some(json!(""))));
    let all = [
        Some(kind),
        Some(r#ref),
        Some(card_title),
        Some(rows),
        Some(mark),
        turn,
        data,
        form,
        repair,
        what,
    ];
    go((|| {
        let mut a = all.into_iter().map(arg).collect::<R<Vec<_>>>()?;
        a.extend([now, unlone(new_id)?, arg(part)?]);
        row_put(&arg(prev)?, a.try_into().map_err(|_| String::new())?)
    })())
}

/// Port of `replaced_push` (`src/meshpipeline/application/card_rules.py:195`).
pub fn replaced_push(card: Value) -> Result<Value, String> {
    go((|| {
        let c = unlone(card)?;
        let (kind, r#ref, title) = (get(&c, "kind")?, get(&c, "ref")?, title_of(&c)?);
        Ok(
            json!({"kind": kind, "ref": r#ref, "title": title, "rows": [], "more": 0, "buttons": [], "state": "replaced"}),
        )
    })())
}

/// Port of `changed_push` (`src/meshpipeline/application/card_rules.py:202`).
pub fn changed_push(row: Value) -> Result<Value, String> {
    go((|| {
        let r = unlone(row)?;
        Ok(
            json!({"live_card": {"id": get(&r, "id")?, "revision": get(&r, "revision")?, "state": get(&r, "state")?}}),
        )
    })())
}

/// Port of `withdrawn` (`src/meshpipeline/application/card_rules.py:207`).
pub fn withdrawn(row: Option<Value>) -> Result<Value, String> {
    go((|| {
        let r = arg(row)?;
        let waits = !r.is_null() && among(&r, "state", &[WAITING, STARTING])?;
        if waits {
            with(&r, &[], vec![("state", json!(WITHDRAWN))])
        } else {
            Ok(Value::Null)
        }
    })())
}

/// Port of `repair_set` (`src/meshpipeline/application/card_rules.py:214`).
pub fn repair_set(
    row: Option<Value>,
    card_id: Value,
    revision: Value,
    choice: Value,
    why: Option<Value>,
    by: Option<Value>,
    now: Value,
) -> Result<Value, String> {
    go((|| {
        let w = [arg_or(why, json!(""))?, arg_or(by, json!("page"))?, now];
        repair_step(
            &arg(row)?,
            &unlone(card_id)?,
            &unlone(revision)?,
            &unlone(choice)?,
            w,
        )
    })())
}

/// Port of `again_row` (`src/meshpipeline/application/card_rules.py:235`).
pub fn again_row(
    row: Option<Value>,
    why: Value,
    job_id: Option<Value>,
    now: Value,
) -> Result<Value, String> {
    go((|| {
        back_again(&arg(row)?, &unlone(why)?, &arg_or(job_id, json!(""))?, now)
    })())
}

/// Port of `hold_part_row` (`src/meshpipeline/application/card_rules.py:252`).
pub fn hold_part_row(
    row: Option<Value>,
    card_id: Value,
    revision: Value,
    part: Value,
) -> Result<Value, String> {
    go((|| {
        holding(
            &arg(row)?,
            &unlone(card_id)?,
            &unlone(revision)?,
            unlone(part)?,
        )
    })())
}

/// Port of `hold_form_row` (`src/meshpipeline/application/card_rules.py:266`).
pub fn hold_form_row(
    row: Option<Value>,
    card_id: Value,
    revision: Value,
    form: Value,
) -> Result<Value, String> {
    go((|| {
        let (row, card_id, revision) = (arg(row)?, unlone(card_id)?, unlone(revision)?);
        if !read_now(&row, &card_id, &revision)? {
            return Ok(Value::Null);
        }
        let next = turn_rs::port::int(&(py_int(&revision)? + 1));
        with(&row, &[], vec![("form", unlone(form)?), ("revision", next)])
    })())
}

/// `can_change(row)`: a started plan with its form can come back for the next run.
fn changes(row: &Value) -> R<bool> {
    Ok(truthy(row)
        && is(&get(row, "state")?, APPROVED)
        && is(&get(row, "kind")?, "plan")
        && truthy(&get(row, "form")?))
}

/// Port of `can_change` (`src/meshpipeline/application/card_rules.py:275`).
pub fn can_change(row: Option<Value>) -> Result<Value, String> {
    go(arg(row).and_then(|r| Ok(json!(changes(&r)?))))
}

/// Port of `again_step` (`src/meshpipeline/application/card_rules.py:281`).
pub fn again_step(
    row: Option<Value>,
    card_id: Value,
    revision: Value,
    part: Value,
    new_id: String,
) -> Result<Value, String> {
    go((|| {
        let (row, card_id, revision, part) = (
            arg(row)?,
            unlone(card_id)?,
            unlone(revision)?,
            unlone(part)?,
        );
        if row.is_null() || is(&get(&row, "state")?, WITHDRAWN) {
            return Ok(step(NONE, &Value::Null, false));
        }
        let back = text_or(&get(&row, "again_of")?)? == text(&card_id)?;
        let other = is(&get(&row, "state")?, APPROVED) && other_card(&row, &card_id, &revision)?;
        let found = match is(&get(&row, "state")?, APPROVED) {
            false => pick(back, OK, OLD),
            true if other => OLD,
            true => pick(changes(&row)?, OK, LOCKED),
        };
        if !is(&get(&row, "state")?, APPROVED) || found != OK {
            return Ok(step(found, &row, false));
        }
        if !truthy(&part) {
            iterate(&part).ok_or_else(|| {
                format!("TypeError: '{}' object is not iterable", type_name(&part))
            })?;
        }
        let data = or_dict(Some(get(&row, "data")?));
        let kept = turn_rs::port::dicts::items_of(&data).ok_or_else(|| no_attr(&data, "items"))?;
        let data = dict_value(
            kept.into_iter()
                .filter(|(k, _)| !is(k, OF_DELIVERED))
                .collect(),
        );
        let part = dict_value(py_dict(&Some(part))?);
        let set = vec![
            ("id", json!(new_id)),
            ("revision", json!(1)),
            ("state", json!(WAITING)),
        ];
        let set = [
            set,
            vec![
                ("again_of", json!(text(&card_id)?)),
                ("part", part),
                ("data", data),
            ],
        ]
        .concat();
        Ok(step(OK, &with(&row, &GONE, set)?, true))
    })())
}

/// Port of `over_row` (`src/meshpipeline/application/card_rules.py:262`).
pub fn over_row(row: Option<Value>, why: Value) -> Result<Value, String> {
    go((|| over(&arg(row)?, &unlone(why)?))())
}

/// Port of `claim_step` (`src/meshpipeline/application/card_rules.py:246`).
pub fn claim_step(
    row: Option<Value>,
    card_id: Value,
    revision: Value,
    now: Value,
) -> Result<Value, String> {
    go((|| {
        claim_on(&arg(row)?, &unlone(card_id)?, &unlone(revision)?, now)
    })())
}

/// Port of `started_row` (`src/meshpipeline/application/card_rules.py:262`).
pub fn started_row(
    row: Option<Value>,
    card_id: Value,
    what: Option<Value>,
    now: Value,
) -> Result<Value, String> {
    go((|| {
        started_on(&arg(row)?, &unlone(card_id)?, arg(what)?, now)
    })())
}

/// Port of `unstarted` (`src/meshpipeline/application/card_rules.py:270`).
pub fn unstarted(row: Option<Value>, card_id: Value) -> Result<Value, String> {
    go((|| waiting_again(&arg(row)?, &unlone(card_id)?))())
}

/// Port of `said_of` (`src/meshpipeline/application/card_rules.py:277`).
pub fn said_of(row: Option<Value>) -> Result<Value, String> {
    go(arg(row).and_then(|r| Ok(json!(said_on(&r)?))))
}

/// Port of `gaps_fact` (`src/meshpipeline/application/card_rules.py:299`).
pub fn gaps_fact(found: Value, said: Value, row: Option<Value>) -> Result<Value, String> {
    go((|| {
        Ok(json!(gaps(&unlone(found)?, &unlone(said)?, &arg(row)?)?))
    })())
}

/// Port of `typed_out` (`src/meshpipeline/application/card_rules.py:315`).
pub fn typed_out(text: Value) -> Result<Value, String> {
    go(unlone(text).and_then(|t| {
        let said = self::text(&t)?;
        Ok(json!(
            said.contains(NOT_TYPED) || said.contains(NOBODY_TYPED) || norm(&t)?.is_empty()
        ))
    }))
}

/// Port of `said_refusal` (`src/meshpipeline/application/card_rules.py:320`).
pub fn said_refusal(text: Value, said: Value) -> Result<Value, String> {
    go((|| {
        let s = norm(&unlone(said)?)?;
        let theirs = !s.is_empty() && norm(&unlone(text)?)?.contains(&s);
        Ok(json!(if theirs {
            ""
        } else {
            "`said` must be the user's own words from this message"
        }))
    })())
}

/// Port of `again_asked` (`src/meshpipeline/application/card_rules.py:328`).
pub fn again_asked(row: Option<Value>, key: Option<Value>) -> Result<Value, String> {
    go((|| {
        let (row, key) = (arg(row)?, arg(key)?);
        let gone = !truthy(&row) || !truthy(&get(&row, "key")?);
        if gone || !key.is_null() && text(&get(&row, "key")?)? != text(&key)? {
            Ok(Value::Null)
        } else {
            Ok(row)
        }
    })())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_card_from_before_ids_keeps_its_own_empty_id() {
        let got = front_of(&json!("s"), &json!({"kind": "plan", "id": ""})).unwrap();
        assert_eq!(
            (got["id"].clone(), got["revision"].clone()),
            (json!(""), json!(1))
        );
        assert_eq!(
            card_title("mesh card", &json!(" x ")).unwrap(),
            "Mesh Card · x"
        );
    }
}
