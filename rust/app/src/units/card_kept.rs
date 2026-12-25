//! The older routes' plan card on a part no Opus path owns (`card_press._row`: `sync_plan`, then the card in front),
//! where the sync takes the card back (`card_view.plan_step` says "withdraw": `card_rule.withdraw`, the card kept as
//! withdrawn and the page told). Putting a plan's card up (`put_up`: the brief built from the session,
//! intake_brief.build_brief) is Python's, and so is a withdraw on a part with any study (`_waiting_studies` reads them
//! through the study engine and stops the waiting ones), decided before counting from reads alone, now and a few
//! seconds on (`foresee`), and again after counting should the step have changed in between (the count given back).
//! (Added by agent II.)

use serde_json::{Value, json};

use super::{Session, front, key, push_changed, records_read, user_notes_of};
use crate::stored_json;

/// Why the card is not read here: the older routes' sync puts a plan's card up, or takes one back where a study is.
pub(super) const UNSYNCED: &str = "the older route's card sync writes (put up / taken back)";

/// What `sync_plan` does to the card.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Sync {
    Nothing,
    Withdraw,
    /// Python's: a plan's card put up.
    Put,
}

/// `sync_plan`'s step at `when`: `plan_step` over the approval, the card in front and the notes (any failure there,
/// a gate that is no dict included, is its own `except`: nothing).
async fn step(session: &Session, sid: &str, when: f64) -> Result<Sync, String> {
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
        return Ok(Sync::Nothing);
    };
    let row = front(sid).await?;
    let row = (!row.is_null()).then_some(row);
    let notes = user_notes_of(sid).await?;
    let Ok(got) = card_view_rs::port::plan_step(a, row, notes, json!(when)) else {
        return Ok(Sync::Nothing);
    };
    Ok(
        match got
            .get("$tuple")
            .and_then(|t| t.get(0))
            .and_then(Value::as_str)
        {
            Some("withdraw") => Sync::Withdraw,
            Some("put") => Sync::Put,
            _ => Sync::Nothing,
        },
    )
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

/// Before counting: what `sync_plan` does when the card is read, `ahead` seconds from now at the latest; Err when it is
/// Python's (a plan's card put up, a withdraw beside a study, a step that changes within the window, a record any of
/// the card's reads takes that only Python's `json.loads` reads). Reads only.
pub(super) async fn foresee(session: &Session, sid: &str, ahead: f64) -> Result<Sync, String> {
    records_read(sid).await?;
    let at = super::now();
    let first = step(session, sid, at).await?;
    if step(session, sid, at + ahead).await? != first || first == Sync::Put {
        return Err(UNSYNCED.into());
    }
    if first == Sync::Withdraw && has_studies(sid).await != Some(false) {
        return Err(UNSYNCED.into());
    }
    Ok(first)
}

/// `sync_plan` when the card is read: nothing, or the card in front taken back (`card_rule.withdraw`: kept as
/// withdrawn, the page told). Err with `UNSYNCED` when it is Python's now (the step moved on since `foresee`).
pub(super) async fn sync(session: &Session, sid: &str) -> Result<(), String> {
    match step(session, sid, super::now()).await? {
        Sync::Nothing => Ok(()),
        Sync::Put => Err(UNSYNCED.into()),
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
            let body = stored_json::dumps(&stored_json::from_port(taken));
            if let Err(e) = crate::storage::put_bytes(
                &key(sid, "front_card.json"),
                body.into_bytes(),
                "application/json",
            )
            .await
            {
                eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
            }
            // (`withdraw` tells the page whether or not the write held)
            push_changed(sid).await;
            Ok(())
        }
    }
}
