//! The older routes' plan card on a part no Opus path owns (`card_press._row`: `sync_plan`, then the card in front).
//! The sync takes the card back (`card_view.plan_step` says "withdraw": `card_rule.withdraw`, the card kept as
//! withdrawn and the page told), or puts the plan's card up (`plan_step` says "put": `card_rule.put_up(sid, "plan",
//! None, title, rows=_plan_rows(session), what=mark)`): the rows are `brief_rows(approval.approved_card(session) or
//! {})` - the request card intake_brief.build_brief makes (units/plan_brief.rs; any exception there is no card, so no
//! rows), less what the approved card drops, with its plan line (`flow.plan_line`, whose exception ends the sync:
//! nothing written) - and the card in front is changed in place at its next revision, or a new card goes up
//! (card-rules-rs `put_rows`, `finger_of`, `put_same`, `put_row`), kept and the
//! page told (`push_changed`); the same plan told again changes nothing. The same sync runs when the card is read after
//! a kept route's chat turn (card_view `kept_foresee` / `kept_synced`, units/message_runs/intake_turn.rs), foreseen over
//! the conversation with the turn's message. (Added by agent II; the put by agent UU; the chat turn's by agent AB.)
//!
//! Python's, decided before counting from reads alone, now and a few seconds on (`foresee`), and again after counting
//! should the step have changed in between (the count given back, nothing written): a withdraw or a put on a part with
//! any study (`_waiting_studies` reads them through the study engine and stops the waiting ones), a put whose card in
//! front it would replace and push (`put_replaced`: a waiting study, family, version or change card), and a put whose
//! brief plan_brief.rs leaves to Python (a whole thermal model's job sheet, a document only Python's `json.loads`
//! reads).

use serde_json::{Value, json};

use super::{Session, front, key, push_changed, records_read, user_notes_of};
use crate::stored_json;
use crate::units::model_card::Fail;
use crate::units::plan_brief::{self, BriefSession};

/// Why the card is not read here: the older routes' sync writes what only Python writes.
pub(super) const UNSYNCED: &str = "the older route's card sync writes (put up / taken back)";
/// A sync beside a study of the part's (`_waiting_studies` reads them all through the study engine).
const STUDIES: &str = "the older route's card sync beside a study of the part's";

/// `approval._CARD_DROPS`: what the approved card leaves out of the brief.
const CARD_DROPS: [&str; 5] = [
    "requirements_text",
    "review_brief_text",
    "part_matches",
    "user_notes",
    "proceed_ask",
];

/// What `sync_plan` does to the card.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Sync {
    Nothing,
    Withdraw,
    /// A plan's card put up (or the one waiting changed to it).
    Put,
}

/// `sync_plan`'s step at `when` and its mark (`what`, the plan's finger for a put): `plan_step` over the approval, the
/// card in front and the notes (any failure there, a gate that is no dict included, is its own `except`: nothing).
async fn step(session: &Session, sid: &str, when: f64) -> Result<(Sync, String), String> {
    // `a = (getattr(session, "intake_gate", None) or {}).get("approval") or {}`
    let gate = &session.fields["intake_gate"];
    let a = if !vocabulary_rs::port::truthy(gate) {
        json!({})
    } else if let Some(m) = stored_json::dict(gate) {
        m.get("approval")
            .filter(|v| vocabulary_rs::port::truthy(v))
            .cloned()
            .unwrap_or_else(|| json!({}))
    } else {
        return Ok((Sync::Nothing, String::new()));
    };
    let row = front(sid).await?;
    let row = (!row.is_null()).then_some(row);
    let notes = user_notes_of(sid).await?;
    let Ok(got) = card_view_rs::port::plan_step(a, row, notes, json!(when)) else {
        return Ok((Sync::Nothing, String::new()));
    };
    let at = |i: usize| {
        got.get("$tuple")
            .and_then(|t| t.get(i))
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned()
    };
    let what = at(1);
    Ok(match at(0).as_str() {
        "withdraw" => (Sync::Withdraw, what),
        "put" => (Sync::Put, what),
        _ => (Sync::Nothing, what),
    })
}

/// Whether the part has any study (`_waiting_studies` reads them all through the study engine): None when it cannot
/// be read.
async fn has_studies(sid: &str) -> Option<bool> {
    let pool = crate::db::pool()?;
    let id = uuid::Uuid::parse_str(sid).ok()?;
    sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM studies WHERE studies.session_id = $1)")
        .bind(id)
        .fetch_one(pool)
        .await
        .ok()
}

/// Any failure reading what a put does, before anything is written: the request is Python's (`UNSYNCED`).
fn python_now(sid: &str, e: String) -> String {
    if e != UNSYNCED {
        eprintln!("card view: a put is left to Python - session={sid}: {e}");
    }
    UNSYNCED.into()
}

/// `card_rule.title("plan")`.
fn plan_title() -> Result<Value, String> {
    card_rules_rs::port::title("plan".into(), None)
}

/// `_plan_rows(session)`: `brief_rows(approval.approved_card(session) or {})`. Ok(None) when `sync_plan` ends in its
/// own `except` (the approved card's plan line, or the rows, raised: nothing written); Err with `UNSYNCED` when the
/// brief is Python's.
async fn plan_rows(session: &Session, sid: &str) -> Result<Option<Value>, String> {
    let session_side = session;
    let id = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    let brief_session = BriefSession::read(id)
        .await?
        .ok_or("the session went between two reads")?;
    // (one snapshot, as Python's one session object: the plan the step read is the one the rows are made from)
    if !super::same_json(
        &brief_session.card.intake_gate,
        &session.fields["intake_gate"],
    ) {
        return Err("the plan moved on between two reads".into());
    }
    // (the conversation as the caller holds it: the row itself, or before a chat turn the row with the turn's message,
    // so the foresight reads the brief the sync after the turn builds)
    let mut session = brief_session;
    session.fields["messages"] = session_side.fields["messages"].clone();
    session.card.messages = session_side.fields["messages"].clone();
    // `approved_card`: `build_brief(session)` in a `try` (any exception: no card), `not brief`: no card
    let card = match plan_brief::build_brief(&session, None, None).await {
        Err(Fail::Python(e)) => {
            eprintln!("card view: the plan's brief is Python's - session={sid}: {e}");
            return Err(UNSYNCED.into());
        }
        Err(Fail::Raised(e)) => {
            eprintln!("approval: the plan card was not built - session={sid}: {e}");
            json!({})
        }
        Ok(None) => json!({}),
        Ok(Some(brief)) if !vocabulary_rs::port::truthy(&brief) => json!({}),
        Ok(Some(brief)) => {
            let mut card = brief;
            if let Some(m) = card.as_object_mut() {
                m.retain(|k, _| !CARD_DROPS.contains(&k.as_str()));
            }
            // `flow.plan_line(messages or (), {"repair_goal": card.get("repair_goal") or ""})` (outside the `try`)
            let goal = match card.get("repair_goal") {
                Some(g) if vocabulary_rs::port::truthy(g) => g.clone(),
                _ => json!(""),
            };
            let messages = &session.card.messages;
            let messages = if vocabulary_rs::port::truthy(messages) {
                messages.clone()
            } else {
                json!([])
            };
            match flow_rs::port::plan_line(Some(messages), Some(json!({"repair_goal": goal}))) {
                Ok(line) => card["plan_line"] = json!(line),
                Err(e) => {
                    eprintln!(
                        "card press: the plan's card was not brought up to date - session={sid}: {e}"
                    );
                    return Ok(None);
                }
            }
            card
        }
    };
    match card_view_rs::port::brief_rows(card) {
        Ok(rows) => Ok(Some(rows)),
        Err(e) => {
            eprintln!(
                "card press: the plan's card was not brought up to date - session={sid}: {e}"
            );
            Ok(None)
        }
    }
}

/// What a put does, read before anything is written (`put_up(sid, "plan", None, title("plan"), rows=rows,
/// what=what)`, no turn, no data): Ok(None) when it writes nothing (`sync_plan`'s `except`, or the card waiting already
/// says this plan: `put_same`, whose `put_refresh` with no turn and no data keeps nothing), Ok(Some(row)) the card it
/// keeps (`put_row` at `now`, `new_id` on a new card); Err with `UNSYNCED` where it is Python's (its brief, a card in
/// front it would replace, a study it would stop).
async fn put_plan(
    session: &Session,
    sid: &str,
    what: &str,
    now: f64,
    new_id: &str,
) -> Result<Option<Value>, String> {
    let Some(rows) = plan_rows(session, sid).await? else {
        return Ok(None);
    };
    let rows = card_rules_rs::port::put_rows(Some(rows))?;
    let title = plan_title()?;
    let mark = card_rules_rs::port::finger_of(json!(["plan", null, title, rows, what]))?;
    let prev = front(sid).await?;
    let prev = (!prev.is_null()).then_some(prev);
    if card_rules_rs::port::put_same(prev.clone(), mark.clone(), None)? == json!(true) {
        return Ok(None);
    }
    let replaced = card_rules_rs::port::put_replaced(prev.clone(), json!("plan"), Value::Null)?;
    if replaced.as_array().is_none_or(|r| !r.is_empty()) {
        eprintln!("card view: a put would replace the card in front - session={sid}");
        return Err(UNSYNCED.into());
    }
    if has_studies(sid).await != Some(false) {
        return Err(STUDIES.into());
    }
    let row = card_rules_rs::port::put_row(
        prev,
        json!("plan"),
        Value::Null,
        title,
        rows,
        mark,
        Some(json!("")),
        Some(Value::Null),
        Some(Value::Null),
        Some(Value::Null),
        Some(json!(what)),
        json!(now),
        json!(new_id),
        Some(Value::Null),
    )?;
    Ok(Some(row))
}

/// Before counting: what `sync_plan` does when the card is read, `ahead` seconds from now at the latest; Err when it is
/// Python's (a withdraw beside a study, a put `put_plan` leaves to Python, a step that changes within the window, a
/// record any of the card's reads takes that only Python's `json.loads` reads). Reads only.
pub(super) async fn foresee(session: &Session, sid: &str, ahead: f64) -> Result<Sync, String> {
    records_read(sid).await?;
    let at = super::now();
    let (first, what) = step(session, sid, at).await?;
    if step(session, sid, at + ahead).await? != (first, what.clone()) {
        return Err("the older route's card sync changes within the window".into());
    }
    match first {
        Sync::Withdraw if has_studies(sid).await != Some(false) => Err(STUDIES.into()),
        Sync::Put => match put_plan(session, sid, &what, at, "c_foreseen").await {
            Ok(_) => Ok(first),
            // (before counting: why it is Python's, as said)
            Err(e) if e == UNSYNCED => Err(e),
            Err(e) => {
                python_now(sid, e.clone());
                Err(e)
            }
        },
        _ => Ok(first),
    }
}

/// `card_rule._write(sid, row)` of the card in front (`json.dumps(row, default=str)`, a failure logged).
async fn write_front(sid: &str, row: &Value) {
    let body = stored_json::dumps(&stored_json::from_port(row.clone()));
    if let Err(e) = crate::storage::put_bytes(
        &key(sid, "front_card.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
    }
}

/// `sync_plan` when the card is read: nothing, the card in front taken back (`card_rule.withdraw`: kept as withdrawn,
/// the page told), or the plan's card put up (`card_rule.put_up`: kept, the page told). Err with `UNSYNCED` when it is
/// Python's now (the step moved on since `foresee`), before anything is written.
pub(super) async fn sync(session: &Session, sid: &str) -> Result<(), String> {
    let (got, what) = step(session, sid, super::now()).await?;
    match got {
        Sync::Nothing => Ok(()),
        Sync::Put => {
            let new_id = format!("c_{}", &uuid::Uuid::new_v4().simple().to_string()[..12]);
            let put = put_plan(session, sid, &what, super::now(), &new_id).await;
            let Some(row) = put.map_err(|e| python_now(sid, e))? else {
                return Ok(());
            };
            write_front(sid, &row).await;
            push_changed(sid).await;
            eprintln!(
                "card rule: card {} revision {} is plan, in place of nothing - session={sid}",
                py_compat::to_str(&row["id"]),
                py_compat::to_str(&row["revision"]),
            );
            Ok(())
        }
        Sync::Withdraw => {
            if has_studies(sid).await != Some(false) {
                return Err(UNSYNCED.into());
            }
            let row = front(sid).await?;
            let taken = card_rules_rs::port::withdrawn((!row.is_null()).then_some(row))?;
            if taken.is_null() {
                return Ok(());
            }
            // `CR._write`: `json.dumps(row, default=str)`, a failure logged
            write_front(sid, &taken).await;
            // (`withdraw` tells the page whether or not the write held)
            push_changed(sid).await;
            Ok(())
        }
    }
}
