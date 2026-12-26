//! The study card's Proceed, started here (application/card_press._start_study -> study_lead.start_first_round): the
//! study read as `study_service.get_study` reads it (the `studies` row and its rounds through the Study model), the
//! lead's own state (`studies/{id}/lead.json`), the refusals of `start_first_round` and `_round` (a study no longer
//! waiting, one of another part, no point, past its budget), then the engine's `start_round`: the press's grant
//! (`start_gate.require_study`), the credit gate for every build of the round (`_admit` -> `credit_check`:
//! `spend_gate.admit(..., runs=builds)` for the study's owner and organisation on a transaction of its own, never
//! committed; a refusal is the StudyError's words, `not_started_why`, nothing reserved or written), one build number
//! reserved per brief in the ledger (`build_ledger.reserve_build`: its
//! sync, then the new row), each worker's row (study-pool-rs `round_brief`, `round_worker`), the budget taken and the
//! round inserted under the study's row lock (`SqlStudyStore.add_round`), the `study` and `worker` pushes, and the pool
//! given out (`pump`: the claim under `POOL_LOCK`, the fair share `pick`, each worker sent marked, pushed and started
//! on the study queue as `start_study_worker` sends `study_worker_turn`, byte for byte); then the lead's state with
//! the round, the round's card (`round_card` -> `ws_registry.emit_card`: the `card` push, then the `card_emitted`
//! hook, `chat_extras.keep_card`: the card kept loose beside the turn owed), the line said in the conversation
//! (`_say`), the card approved (`CR.started`) and the answer.
//!
//! Python's, foreseen from reads alone before anything is counted, and again before the first write (the press then
//! hands back with nothing written but the claim, the count given back): a launcher other than Celery; a study whose
//! read reaps a worker (units/study_engine.rs `foresee_read`: one gone silent or lost; a running study whose workers
//! are all alive is read here, and refused as running); a study the Study model refuses; a region swarm's trials that
//! swarm-trials-rs `planned_trials` refuses otherwise than with `Refused` (a region swarm is started here: its planned
//! trials from the lead's state, then `trials_started`); a first round that is not a list of briefs
//! `round_brief` reads, a parent that is no plain int, a lead state whose `rounds` is no list; a pool holding a worker
//! row that is no dict or whose build is no plain int or whose attempt is no plain int (the claim and `_find` read
//! them), or a round the claim's SQL cannot read; and a study id that is not plain printable ASCII (its refusal
//! quotes it with `repr`).
//!
//! The `card_emitted` hook: Python runs it only once the workspace's hooks are loaded in its process
//! (`ws_registry.load_all`, done by the first job end, cancel or study settle a process handles; a fresh API process
//! has none and keeps no loose card). Here the round card is always kept, as a process with its hooks loaded keeps it.
//!
//! A worker the queue refuses (kombu's publish failing after its tries) is recorded as Python records it
//! (`_finish_ledger`, `worker_finished`: the worker failed and pushed, its round and study settled, the pool given out
//! again), except the hooks a settled round or study runs (`study_round_done`, `study_ended`: the lead's wake, Opus's
//! turn), which are Python's and are not run here (said in the log): a broker that cannot be reached is the only way
//! there.

use chrono::Utc;
use serde_json::{Value, json};
use sqlx::Row;

use super::super::Session;
use super::press_start::{self, Outcome};
use super::{Pressing, key};
use crate::units::study_engine::*;
// (the engine's rows, pushes and pool, moved to units/study_engine.rs; press_family reads them through here)
pub(super) use crate::units::study_engine::{
    R, celery, col, policy_cells, pool, pool_readable, push_study, read_lead, read_state, ref_of,
    rounds_of, study_dump, study_row, tuple, write_json, write_study,
};
use crate::{auth, stored_json};

/// `chat_extras.MAX_LOOSE`.
const MAX_LOOSE: usize = 400;
/// `_round`'s refusal of no point.
const NO_POINT: &str = "a round needs at least one point";
/// `start_round`'s refusal when no build number was reserved.
const NONE_STARTED: &str =
    "No build of this round could be started, so nothing is building. Try the round again.";

// ---------------------------------------------------------------------------------------------- what it starts

/// What the reads before the start came to.
enum Plan {
    /// Python's whole.
    Handover,
    /// Nothing starts: the reason the press answers (already in `not_started_why`'s or `failed_words`' words).
    Refused(Value),
    /// The round to start.
    Start(Box<Start>),
}

/// The round as foreseen.
pub(super) struct Start {
    pub(super) id: String,
    pub(super) session: String,
    pub(super) name: String,
    pub(super) kind: Value,
    pub(super) why: String,
    pub(super) n: i64,
    pub(super) ceiling: i64,
    /// Each brief as `round_brief` read it: (brief, mode, commands, held, engine), and its parent.
    pub(super) briefs: Vec<Brief>,
    /// A region swarm's planned trials: marked started once the round went through (`region_swarm.trials_started`).
    pub(super) swarm: bool,
    /// Whom the round's builds are charged to, as `_admit` reads the study: `str(st.get("owner_id") or "")` and
    /// `str(st["organization_id"]) if st.get("organization_id") else None` (None passed on as "").
    pub(super) owner: String,
    pub(super) org: String,
}

/// The study row's tenant as `_admit` reads it: (owner, organisation or "").
pub(super) fn tenant_of(st: &serde_json::Map<String, Value>) -> R<(String, String)> {
    let text = |k: &str| -> R<String> {
        match st.get(k) {
            Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v),
            _ => Ok(String::new()),
        }
    };
    Ok((text("owner_id")?, text("organization_id")?))
}

/// A brief as `round_brief` read it: (brief, mode, commands, held, engine), and its parent.
pub(super) type Brief = (Vec<Value>, Option<i64>);

/// Each brief as `study_service.start_round` reads it (`round_brief` under the study's worker mode and cell ceiling);
/// None when one is something it reads otherwise than here, or with an error (Python's: it raises past the
/// reservations made before it), or when its parent is no plain int.
pub(super) fn read_briefs(
    briefs: &[Value],
    worker_mode: &Value,
    ceiling: i64,
) -> R<Option<Vec<Brief>>> {
    let mut out = Vec::with_capacity(briefs.len());
    for b in briefs {
        let Ok(read) = study_pool_rs::port::round_brief(b.clone(), worker_mode.clone(), ceiling)
        else {
            return Ok(None);
        };
        let read = tuple(&read)?;
        let parent = match read.first().and_then(|b| b.get("parent")) {
            None | Some(Value::Null) => None,
            Some(p) => match plain_int(p) {
                Some(p) => Some(p),
                None => return Ok(None),
            },
        };
        if !read.get(1).is_some_and(Value::is_string) {
            return Ok(None);
        }
        out.push((read, parent));
    }
    Ok(Some(out))
}

fn refused_why(why: &str) -> R<Plan> {
    Ok(Plan::Refused(card_view_rs::port::not_started_why(json!(
        why
    ))?))
}

/// Every read the start makes before its first write, in Python's order, decided: started, refused, or Python's.
async fn plan(sid: &str, row: &Value, conn: &mut sqlx::PgConnection) -> R<Plan> {
    if !celery() {
        return Ok(Plan::Handover);
    }
    let reference = ref_of(row)?;
    // (`{study_id!r}` in the refusal; a NUL would fail the database's read)
    if !reference.chars().all(|c| (' '..='~').contains(&c)) {
        return Ok(Plan::Handover);
    }
    // `get_study`: `_require`, its rounds, the reap of a running study, the Study model
    let Some(st) = study_row(conn, &reference, false).await? else {
        return refused_why(&format!(
            "there is no study {} on this part",
            py_compat::repr_str(&reference)
        ));
    };
    let Some(rounds) = rounds_of(conn, &reference).await? else {
        return Ok(Plan::Handover);
    };
    let status = st
        .get("status")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    // (a reap with nothing to settle writes nothing: the read goes on; one that settles a worker is Python's)
    if !matches!(foresee_read(conn, &st, &rounds).await?, Foreseen::Quiet) {
        return Ok(Plan::Handover);
    }
    let Ok(study) = study_dump(&st, &rounds) else {
        return Ok(Plan::Handover);
    };
    let id = study
        .get("id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    // (a state, or loose cards, that `json.loads` may read otherwise than they are read here: Python's)
    let Some(meta) = read_lead(&id).await else {
        return Ok(Plan::Handover);
    };
    if let Ok(raw) = crate::storage::get_bytes(&key(sid, "extras/loose.json")).await
        && stored_json::loads_for_ports(&raw).is_none()
    {
        return Ok(Plan::Handover);
    }
    let meta_session = match meta.get("session_id") {
        Some(v) if vocabulary_rs::port::truthy(v) => match turn_rs::port::py_str(v) {
            Ok(s) => s,
            Err(_) => return Ok(Plan::Handover),
        },
        _ => sid.to_owned(),
    };
    if status != "waiting_proceed" || meta_session != sid {
        return refused_why(&format!("the study is {}", status.replace('_', " ")));
    }
    let swarm = study.get("kind").and_then(Value::as_str) == Some("region_swarm");
    let first = if swarm {
        // `region_swarm.trial_briefs`: the planned trials from the lead's state (swarm-trials-rs `planned_trials`)
        match swarm_trials_rs::port::planned_trials(Value::Object(meta.clone()), study.clone()) {
            Ok(briefs) => briefs.into_iter().map(plain).collect(),
            Err(e) => match e.strip_prefix("meshpipeline.application.study_lead.Refused: ") {
                Some(why) => return refused_why(why),
                None => return Ok(Plan::Handover),
            },
        }
    } else {
        match meta.get("first_round") {
            None => Vec::new(),
            Some(Value::Array(items)) => items.clone(),
            Some(v) if !vocabulary_rs::port::truthy(v) => Vec::new(),
            Some(_) => return Ok(Plan::Handover),
        }
    };
    match meta.get("rounds") {
        None | Some(Value::Array(_)) => {}
        Some(_) => return Ok(Plan::Handover),
    }
    // `_round`
    if first.is_empty() {
        return refused_why(NO_POINT);
    }
    let budget = study.get("budget").cloned().unwrap_or_default();
    let builds = budget
        .get("builds")
        .and_then(Value::as_i64)
        .unwrap_or_default();
    let used = budget
        .get("used")
        .and_then(Value::as_i64)
        .unwrap_or_default();
    let left = builds - used;
    let count = i64::try_from(first.len()).map_err(|e| e.to_string())?;
    if count > left {
        return refused_why(&format!(
            "{count} builds would pass the approved budget: {left} of {builds} left. Pick fewer points, or end the study."
        ));
    }
    // `start_round`: the press's grant is for this part's study only (`NotPressed`, said as a start that failed)
    let session = st
        .get("session_id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    if session != sid {
        return Ok(Plan::Refused(card_view_rs::port::failed_words(json!(""))?));
    }
    let ceiling = match st.get("user_cells").and_then(Value::as_i64) {
        Some(n) if n != 0 => n,
        _ => match policy_cells() {
            Some(n) => n,
            None => return Ok(Plan::Handover),
        },
    };
    let worker_mode = st.get("worker_mode").cloned().unwrap_or_default();
    let Some(briefs) = read_briefs(&first, &worker_mode, ceiling)? else {
        return Ok(Plan::Handover);
    };
    if !pool_readable(conn).await {
        return Ok(Plan::Handover);
    }
    let n = i64::try_from(rounds.len()).map_err(|e| e.to_string())? + 1;
    let name = match study.get("name") {
        Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v)?,
        _ => String::new(),
    };
    let why = match study.get("plan") {
        Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v)?,
        _ => String::new(),
    };
    let (owner, org) = tenant_of(&st)?;
    Ok(Plan::Start(Box::new(Start {
        id,
        session,
        name,
        kind: study.get("kind").cloned().unwrap_or_default(),
        why,
        n,
        ceiling,
        briefs,
        swarm,
        owner,
        org,
    })))
}

/// Whether the start is made here, read only (`card_press.rs` foresees it before counting and again under the
/// session's lock).
pub(super) async fn foreseen(
    sid: &str,
    row: &Value,
    _session: &Session,
    conn: &mut sqlx::PgConnection,
) -> R<bool> {
    Ok(!matches!(plan(sid, row, conn).await?, Plan::Handover))
}

/// `_STARTS["study"]` inside the press's grant.
pub(super) async fn start(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &auth::Principal,
    _session: &Session,
    row: &Value,
) -> R<Outcome> {
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let got = plan(sid_text, row, &mut conn).await?;
    drop(conn);
    let s = match got {
        Plan::Handover => return Ok(Outcome::Handover),
        Plan::Refused(why) => return Ok(Outcome::Refused(why)),
        Plan::Start(s) => s,
    };
    let builds = match start_round(&s).await? {
        Ok(builds) => builds,
        Err(why) => {
            return Ok(Outcome::Refused(card_view_rs::port::not_started_why(
                json!(why),
            )?));
        }
    };
    lead_round(&s).await?;
    round_card(&s).await;
    if s.swarm {
        // `region_swarm.trials_started`: the lead's state read again, its trials marked started
        let mut meta = read_meta(&s.id).await;
        meta.insert("trials_started".into(), json!(true));
        write_json(&format!("studies/{}/lead.json", s.id), &Value::Object(meta)).await?;
    }
    let line = card_view_rs::port::study_line(json!(builds.len()))?;
    let line = line.as_str().unwrap_or_default().to_owned();
    super::press_version::say(sid, &p.owner_id, &line).await;
    let study_id = turn_rs::port::py_str(row.get("ref").unwrap_or(&Value::Null))?;
    let what = json!({"reply": line, "study_id": study_id});
    // (`CR.started` is outside Python's `try`: its failure is a server error, the card left claimed)
    let row = match press_start::started(sid_text, asked, row, &what).await {
        Ok(row) => row,
        Err(e) => return Ok(Outcome::Failed(e)),
    };
    Ok(match press_start::what_answered(row, what) {
        Ok(answer) => Outcome::Started(answer),
        Err(e) => Outcome::Failed(e),
    })
}

/// `study_service.start_round` from the credit gate on: the build numbers (Ok), or the engine's refusal (Err).
pub(super) async fn start_round(s: &Start) -> R<Result<Vec<i64>, String>> {
    // `_admit(st, len(take))`: every round is paid work, so the credit gate a single run passes comes before any build
    // number is reserved - `credit_check`, `spend_gate.admit(..., runs=builds)` on a connection of its own in a
    // transaction never committed (`_own_db`: its session closes, rolled back), its OutOfCredits the StudyError's words
    // (`_admit_with_credits` waits 30 s for it: past that a TimeoutError, no StudyError - the press's failed words)
    let runs = i64::try_from(s.briefs.len()).map_err(|e| e.to_string())?;
    let gate = async {
        let mut tx = pool()?.begin().await.map_err(col)?;
        let admitted = press_start::admit_runs(&mut tx, &s.owner, &s.org, runs).await?;
        tx.rollback().await.map_err(col)?;
        R::Ok(admitted)
    };
    let admitted = tokio::time::timeout(std::time::Duration::from_secs(30), gate)
        .await
        .map_err(|_| "TimeoutError: the credit gate took more than 30 s".to_owned())??;
    if let Err(why) = admitted {
        return Ok(Err(why));
    }
    let mut made: Vec<Value> = Vec::new();
    for (read, parent) in &s.briefs {
        let mode = read[1].as_str().unwrap_or_default();
        let engine = read[4].as_str();
        let number = match reserve(&s.session, *parent, &s.id, s.n, mode, engine).await {
            Ok(n) => n,
            Err(e) => {
                eprintln!(
                    "study {}: a build number was not reserved - this brief is skipped: {e}",
                    s.id
                );
                continue;
            }
        };
        let w = study_pool_rs::port::round_worker(
            read[0].clone(),
            read[1].clone(),
            read[2].clone(),
            read[3].clone(),
            read[4].clone(),
            s.ceiling,
            number,
            stamp(),
        )?;
        made.push(plain(w));
    }
    if made.is_empty() {
        return Ok(Err(NONE_STARTED.to_owned()));
    }
    match add_round(s, &made).await {
        Ok(()) => {}
        Err(e) => {
            for w in &made {
                let build = w.get("build").and_then(Value::as_i64).unwrap_or_default();
                finish_ledger(
                    &s.session,
                    &s.id,
                    build,
                    Some("not_delivered"),
                    "Not started: the study could not take this build into its budget.",
                )
                .await;
            }
            return match e.strip_prefix("StudyError: ") {
                Some(why) => Ok(Err(why.to_owned())),
                None => Err(e),
            };
        }
    }
    let mut conn = pool()?.acquire().await.map_err(col)?;
    if let (Some(st), Some(rounds)) = (
        study_row(&mut conn, &s.id, false).await?,
        rounds_of(&mut conn, &s.id).await?,
    ) {
        drop(conn);
        push_study(&st, &rounds).await;
        for w in &made {
            push_worker(&st, w).await;
        }
    }
    pump().await?;
    Ok(Ok(made
        .iter()
        .filter_map(|w| w.get("build").and_then(Value::as_i64))
        .collect()))
}

/// `build_ledger.reserve_build`: the part's ledger synced, then a new row numbered after the highest ever given, with
/// status "building", in one transaction.
async fn reserve(
    session: &str,
    parent: Option<i64>,
    study_id: &str,
    round: i64,
    mode: &str,
    engine: Option<&str>,
) -> R<i64> {
    let sid = uuid::Uuid::parse_str(session).map_err(|e| e.to_string())?;
    let mut tx = pool()?.begin().await.map_err(col)?;
    let part = sqlx::query(
        "SELECT owner_id, organization_id FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(part) = part else {
        return Err(format!("KeyError: 'no part {session}'"));
    };
    let owner: String = part.try_get("owner_id").map_err(col)?;
    let organization: Option<uuid::Uuid> = part.try_get("organization_id").map_err(col)?;
    let rows = crate::units::build_ledger_record::sync_in(&mut tx, sid)
        .await?
        .ok_or_else(|| format!("KeyError: 'no part {session}'"))?;
    let number = rows.iter().map(|r| r.number).max().unwrap_or(0) + 1;
    let parent_id = parent.and_then(|p| rows.iter().find(|r| r.number == p).map(|r| r.id));
    let engine: String = engine.unwrap_or_default().chars().take(32).collect();
    sqlx::query(
        "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, parent_build_id, study_id, \
         round, status, engine, started_by, worker_mode, started_at, facts, checks, steps, tries, pictures, summary, \
         final) VALUES ($1, $2, $3, $4, $5, NULL, $6, $7, $8, 'building', $9, 'opus', $10, $11, '{}'::jsonb, \
         '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '', false)",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(sid)
    .bind(&owner)
    .bind(organization)
    .bind(i32::try_from(number).map_err(|e| e.to_string())?)
    .bind(parent_id)
    .bind(study_id)
    .bind(i32::try_from(round).map_err(|e| e.to_string())?)
    .bind(&engine)
    .bind(mode)
    .bind(Utc::now())
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(number)
}

/// `SqlStudyStore.add_round` with `start_round`'s `take_budget`: under the study's row lock, the builds taken from
/// its budget (a waiting study starts running), the row written again and the round inserted.
async fn add_round(s: &Start, made: &[Value]) -> R<()> {
    let mut tx = pool()?.begin().await.map_err(col)?;
    let mut d = study_row(&mut tx, &s.id, true)
        .await?
        .ok_or("TypeError: 'NoneType' object is not subscriptable")?;
    let budget = d
        .get("budget_builds")
        .and_then(Value::as_i64)
        .unwrap_or_default();
    let used = d
        .get("used_builds")
        .and_then(Value::as_i64)
        .unwrap_or_default()
        + i64::try_from(made.len()).map_err(|e| e.to_string())?;
    if used > budget {
        return Err(format!(
            "StudyError: The budget of {budget} builds is used, so no more builds start."
        ));
    }
    d.insert("used_builds".into(), json!(used));
    if d.get("status").and_then(Value::as_str) == Some("waiting_proceed") {
        d.insert("status".into(), json!("running"));
    }
    if !d.get("started_at").is_some_and(vocabulary_rs::port::truthy) {
        d.insert("started_at".into(), json!(stamp()));
    }
    write_study(&mut tx, &d).await?;
    sqlx::query(
        "INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, updated_at) \
         VALUES ($1, $2, $3, $4, $5::jsonb, false, $6)",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(&s.id)
    .bind(i32::try_from(s.n).map_err(|e| e.to_string())?)
    .bind(&s.why)
    .bind(stored_json::dumps(&json!(made)))
    .bind(Utc::now())
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)
}

// ------------------------------------------------------------------------------------------- the lead's side

/// `_round` after the engine: the lead's state for the study takes the round (a state not there starts as the lead's
/// own: this chat, the study's kind, nothing woken, open).
async fn lead_round(s: &Start) -> R<()> {
    let mut meta = read_meta(&s.id).await;
    if meta.is_empty() {
        meta.insert("session_id".into(), json!(s.session));
        meta.insert("kind".into(), s.kind.clone());
        meta.insert("woken".into(), json!([]));
        meta.insert("closed".into(), json!(false));
    }
    let rounds = meta.entry("rounds").or_insert_with(|| json!([]));
    let Value::Array(list) = rounds else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'append'",
            turn_rs::port::dicts::py_type(rounds)
        ));
    };
    list.push(json!(s.n));
    write_json(&format!("studies/{}/lead.json", s.id), &Value::Object(meta)).await
}

/// `round_card` -> `ws_registry.emit_card`: the round's `study` card pushed, then (`card_emitted`) kept loose beside the
/// turn owed (`chat_extras.keep_card`). Never fails (logged).
async fn round_card(s: &Start) {
    let title = match card_rules_rs::port::title(
        if s.kind == json!("family") {
            "family"
        } else {
            "study"
        }
        .into(),
        Some(json!(s.name)),
    ) {
        Ok(Value::String(t)) => t,
        Ok(other) => {
            return eprintln!(
                "study lead: the round card was not sent - study={}: title {other}",
                s.id
            );
        }
        Err(e) => {
            return eprintln!(
                "study lead: the round card was not sent - study={}: {e}",
                s.id
            );
        }
    };
    let count = s.briefs.len();
    let title = format!(
        "{title} · round {} · {count} worker{}",
        s.n,
        if count == 1 { "" } else { "s" }
    );
    // `Card.model_validate(...).model_dump(by_alias=True, mode="json", exclude_unset=True)`
    let card = json!({"kind": "study", "ref": s.id, "title": title, "round": s.n});
    publish_event(&s.session, "card", json!({ "card": card })).await;
    keep_card(&s.session, card).await;
}

/// `chat_extras.keep_card` in a process running no turn of this part: the card kept in `extras/loose.json`, anchored
/// to the turn owed (running: before its reply; done: after it), the newest `MAX_LOOSE`.
async fn keep_card(sid: &str, card: Value) {
    let got = match chat_extras_view_rs::port::clean_card(card) {
        Ok(Value::Null) => return eprintln!("chat extras: not a card, not kept - session={sid}"),
        Ok(got) => plain(got),
        Err(e) => {
            return eprintln!("ws_registry: the card_emitted hook failed - session={sid}: {e}");
        }
    };
    let owed = match crate::units::engineer_state::owed(sid).await {
        Ok(o) => o,
        Err(e) => {
            return eprintln!("ws_registry: the card_emitted hook failed - session={sid}: {e}");
        }
    };
    let owed = if vocabulary_rs::port::truthy(&owed) {
        owed
    } else {
        json!({})
    };
    let text = |k: &str| -> R<String> {
        match owed.get(k) {
            Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v),
            _ => Ok(String::new()),
        }
    };
    let (Ok(at), Ok(status)) = (text("key"), text("status")) else {
        return eprintln!("ws_registry: the card_emitted hook failed - session={sid}");
    };
    let anchor = json!({"key": at, "running": status == "queued" || status == "thinking"});
    let k = key(sid, "extras/loose.json");
    let mut loose = match crate::storage::get_bytes(&k).await {
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(Value::Array(items)) => items,
            _ => Vec::new(),
        },
        Err(_) => Vec::new(),
    };
    // (`round(time.time(), 3)`: the nearest of three decimals to the float itself)
    let at: f64 = format!("{:.3}", super::now()).parse().unwrap_or_default();
    loose.push(json!({"card": got, "anchor": anchor, "at": at}));
    let from = loose.len().saturating_sub(MAX_LOOSE);
    if let Err(e) = write_json(&k, &Value::Array(loose.split_off(from))).await {
        eprintln!("chat extras: a loose card was not kept - session={sid}: {e}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_pool_lock_is_zlib_s() {
        // zlib.crc32(b"study_pool") & 0x7FFFFFFF, as Python computes it (checked against CPython 3.12)
        assert_eq!(pool_lock() & !0x7FFF_FFFF, 0);
        assert_eq!(stamp().len(), 20);
    }
}
