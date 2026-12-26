//! The family card's Proceed, started here (application/card_press._start_family -> version_service.start_family):
//! the family's proposal (`_family_of`: the newest of this part for the card's study), then either its first round
//! or, on a family already started whose adding card is in front, the round that adds meshes to it
//! (`_start_extension`).
//!
//! The first round: the members not yet built and their briefs (version-service-rs `family_round`, `_family_brief`),
//! the part's build names when the round's why names the base build (`_names`: the ledger synced and placed,
//! `build_slots.picker_names`), the why (`family_why`), the study engine's `start_round` as press_study.rs runs it
//! (`_require`'s study, its refusals, the press's grant, the briefs the budget has room for, one build reserved per
//! brief, the round added, the pushes and the pool given out), each member's build kept in the plan, and the proposal
//! marked started with its payload (`update_proposal`).
//!
//! The adding round: the meshes added and their briefs (`added_round`, `_added_brief`), the study reopened
//! (`study_service.reopen_study`: under its row lock an ended or stopped one runs again, its budget raised by the
//! meshes added and its cell ceiling to their largest count, then its push), `start_round` with `added_why`, each
//! added mesh's build, the lead told (`study_lead.reopened`: the study's lead.json open again for this chat, the
//! chat's study_lead.json listing it last), the plan with the added meshes in size order (`extended`), and the
//! proposal marked started. Then `family_line`, the line said (`_say`), the card approved (`CR.started`) and the
//! answer.
//!
//! A refusal: no such family on this part, or one already started that adds nothing (`VersionError`), and since main
//! #699 the study engine's own refusals (`StudyError`, `StudyNotFound`: `_start_family` catches them too), the credit
//! gate every round passes (`start_round`'s `_admit`, press_study.rs) among them, in `not_started_why`'s words;
//! anything else that stops it (the press's grant, a payload the briefs cannot be made from) in `failed_words`' plain
//! words; each with what Python writes before it written here too (the part's ledger synced for the names; the study
//! reopened).
//!
//! Python's, foreseen from reads alone before anything is counted, and again under the session's lock before the
//! first write (the press then hands back with nothing written but the claim, the count given back): a launcher
//! other than Celery; a card naming a study that is not plain printable ASCII; a proposal whose payload is no JSON
//! object, or a plan member that reads like one of the bindings' markers; a brief the study engine reads otherwise
//! than here (press_study.rs `read_briefs`), a pool the claim reads otherwise; a why or plan that fails only after
//! a write (`family_why` past the names, `added_why` and `extended` past the reopen, a plan member whose role cannot
//! key the answer Python builds after every write, a reopened study its contract refuses); a payload holding a dict
//! the version port reads as an object (`{"$object", "attrs"}`, `{"$repr", "text"}`) or an `extend` that is a lone
//! `$` key; a cell ceiling past 64 bits; and
//! for the adding round a lead state or chat state `json.loads` may read otherwise than here, or a chat state whose
//! `studies` is no list.

use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::Session;
use super::press_start::{self, Outcome};
use super::press_study::{
    self, R, Start, col, pool, read_briefs, read_lead, read_state, ref_of, study_row,
};
use super::{Pressing, key};
use crate::{auth, stored_json};

/// `NotFound`'s words in `_family_of`.
const NO_FAMILY: &str = "there is no such mesh family on this part";
/// `start_family`'s refusal of a family already started that adds nothing.
const STARTED: &str = "that mesh family has already started";

/// The family's proposal (`_family_of`).
struct Proposal {
    id: String,
    status: String,
    payload: Value,
}

/// What the reads before the start came to.
enum Plan {
    /// Python's whole.
    Handover,
    /// Nothing starts and nothing is written: the reason the press answers.
    Refused(Value),
    /// The family's first round.
    Family(Box<Family>),
    /// The round that adds meshes to a family already started.
    Extend(Box<Extension>),
}

/// The first round as foreseen.
struct Family {
    proposal: String,
    pay: Value,
    /// The plan's positions of the members built, in order.
    todo: Vec<usize>,
    /// `family_round`'s members built, as it gives them (for `family_why`).
    members: Value,
    /// Whether the part's build names are read first (`len(todo) != 3`).
    names: bool,
    /// `start_round` on the study as read: its round (its why still to be said), or its refusal's answer.
    round: Result<Box<Start>, Value>,
}

/// The adding round as foreseen.
struct Extension {
    proposal: String,
    pay: Value,
    adds: Vec<Value>,
    /// The study as read, and the cell ceiling it is reopened with (`added_round`'s third value).
    study: Map<String, Value>,
    cells: i64,
    /// `start_round` after the reopen: its round, or its refusal's answer (no room).
    round: Result<Box<Start>, Value>,
    /// The chat's study_lead.json as read.
    chat: Map<String, Value>,
}

/// `card_view.failed_words("")`.
fn failed() -> R<Value> {
    card_view_rs::port::failed_words(json!(""))
}

fn refused_why(why: &str) -> R<Plan> {
    Ok(Plan::Refused(not_started(why)?))
}

/// `card_view.not_started_why(str(exc))`: a `VersionError` or (since main #699) a `StudyError` of the study engine,
/// `StudyNotFound` included, as `_start_family` says it.
fn not_started(why: &str) -> R<Value> {
    card_view_rs::port::not_started_why(json!(why))
}

/// `study_service._require`'s refusal.
const NO_STUDY: &str = "That study was not found.";
/// `reopen_study`'s refusal of a study still waiting for its own first Proceed.
const NOT_REOPENED: &str = "This study has not started; the card in front starts it.";

/// `_family_of`: the newest family proposal of this part for the study, oldest first by (created_at, id).
async fn family_of(conn: &mut sqlx::PgConnection, sid: &str, study: &str) -> R<Option<Proposal>> {
    let rows = sqlx::query(
        "SELECT id, session_id::text AS session_id, status, payload::text AS payload FROM version_proposals \
         WHERE version_proposals.study_id = $1 AND version_proposals.kind = 'family' \
         ORDER BY version_proposals.created_at, version_proposals.id",
    )
    .bind(study)
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    let mut found = None;
    for r in &rows {
        if r.try_get::<String, _>("session_id").map_err(col)? != sid {
            continue;
        }
        let raw: String = r.try_get("payload").map_err(col)?;
        found = Some(Proposal {
            id: r.try_get("id").map_err(col)?,
            status: r.try_get("status").map_err(col)?,
            payload: stored_json::loads_for_ports(raw.as_bytes()).unwrap_or(Value::Null),
        });
    }
    Ok(found)
}

/// A plan member as the ports hand it over: a plain dict (none of the bindings' markers).
fn plain_member(m: &Value) -> bool {
    m.as_object()
        .is_some_and(|o| !o.keys().any(|k| k.starts_with('$')))
}

/// Whether every member can be a key of the answer's `{m["role"]: m.get("build") for m in pay["plan"]}`, which Python
/// builds only after every write: a member with no role, or one that is a list or a dict, fails the press there (a
/// server-side failure in plain words, the round left started).
fn roles_hold(plan: &[Value]) -> bool {
    plan.iter().all(|m| {
        matches!(
            m.get("role"),
            Some(Value::Null | Value::Bool(_) | Value::Number(_) | Value::String(_))
        )
    })
}

/// Whether a value holds a dict the version port reads as an object or another value rather than a dict
/// (`{"$object": .., "attrs": ..}`, `{"$repr": .., "text": ..}`), which `json.loads` leaves a plain dict.
fn odd_dicts(v: &Value) -> bool {
    match v {
        Value::Object(o) => {
            (o.len() == 2
                && ((o.contains_key("$object") && o.contains_key("attrs"))
                    || (o.contains_key("$repr") && o.contains_key("text"))))
                || o.values().any(odd_dicts)
        }
        Value::Array(items) => items.iter().any(odd_dicts),
        _ => false,
    }
}

/// Every read the start makes before its first write, in Python's order, decided.
async fn plan(sid: &str, row: &Value, conn: &mut sqlx::PgConnection) -> R<Plan> {
    if !press_study::celery() {
        return Ok(Plan::Handover);
    }
    let reference = ref_of(row)?;
    if !reference.chars().all(|c| (' '..='~').contains(&c)) {
        return Ok(Plan::Handover);
    }
    let Some(p) = family_of(conn, sid, &reference).await? else {
        return refused_why(NO_FAMILY);
    };
    let Value::Object(payload) = &p.payload else {
        return Ok(Plan::Handover);
    };
    if odd_dicts(&p.payload) {
        return Ok(Plan::Handover);
    }
    if p.status != "proposed" {
        // `(p["payload"].get("extend") or {}).get("members")`
        // (a dict that reads like one of the bindings' markers comes wrapped in `$object`; a lone `$` key is a
        // marker - no dict - or a dict of the document's own that only Python reads alike: Python's)
        let members = match payload.get("extend") {
            Some(e) if py_compat::truthy(e) => match e.as_object() {
                Some(o) if o.len() == 1 && o.contains_key("$object") => {
                    o["$object"].get("members").cloned()
                }
                Some(o) if o.len() == 1 && o.keys().all(|k| k.starts_with('$')) => {
                    return Ok(Plan::Handover);
                }
                Some(o) => o.get("members").cloned(),
                None => return Ok(Plan::Refused(failed()?)),
            },
            _ => None,
        };
        if !members.as_ref().is_some_and(py_compat::truthy) {
            return refused_why(STARTED);
        }
        return extension(sid, &reference, p, conn).await;
    }
    family(sid, &reference, p, conn).await
}

/// The first round's reads (`start_family` past `_family_of`).
async fn family(sid: &str, study: &str, p: Proposal, conn: &mut sqlx::PgConnection) -> R<Plan> {
    let Ok(got) = version_service_rs::port::family_round(p.payload.clone()) else {
        return Ok(Plan::Refused(failed()?));
    };
    let got = press_study::tuple(&got)?;
    let (Some(Value::Array(members)), Some(Value::Array(briefs))) = (got.first(), got.get(1))
    else {
        return Err(format!("family_round answered {got:?}"));
    };
    // the plan's positions of the members built (`not m.get("kept")`, as family_round took them)
    let plan = p.payload.get("plan").and_then(Value::as_array);
    let todo: Vec<usize> = plan
        .into_iter()
        .flatten()
        .enumerate()
        .filter(|(_, m)| !py_compat::truthy(m.get("kept").unwrap_or(&Value::Null)))
        .map(|(i, _)| i)
        .collect();
    let all_plain = plan.is_some_and(|ms| ms.iter().all(plain_member) && roles_hold(ms));
    if todo.len() != members.len() || !all_plain {
        return Ok(Plan::Handover);
    }
    let names = members.len() != 3;
    // (a why that fails past the names - the ledger synced first - is Python's; names never make it fail)
    if version_service_rs::port::family_why(
        p.payload.clone(),
        Value::Array(members.clone()),
        Some(json!({})),
    )
    .is_err()
    {
        return Ok(if names {
            Plan::Handover
        } else {
            Plan::Refused(failed()?)
        });
    }
    let round = match engine_round(sid, study, briefs, conn).await? {
        Round::Handover => return Ok(Plan::Handover),
        Round::Refused(why) => Err(why),
        Round::Start(s) => Ok(s),
    };
    Ok(Plan::Family(Box::new(Family {
        proposal: p.id,
        pay: p.payload,
        todo,
        members: Value::Array(members.clone()),
        names,
        round,
    })))
}

/// What `start_round` does with the study as read.
enum Round {
    Handover,
    /// A `StudyError` (`not_started_why` of its words) or the grant's `NotPressed` (`failed_words("")`) before the
    /// credit gate and its reservations: the press's answer.
    Refused(Value),
    Start(Box<Start>),
}

/// `study_service.start_round(study, why=..., briefs=...)` up to its reservations, read only: its refusals, the
/// press's grant, the briefs the budget has room for read as it reads them, the pool readable.
async fn engine_round(
    sid: &str,
    study: &str,
    briefs: &[Value],
    conn: &mut sqlx::PgConnection,
) -> R<Round> {
    let Some(st) = study_row(conn, study, false).await? else {
        return Ok(Round::Refused(not_started(NO_STUDY)?));
    };
    let Some(rounds) = press_study::rounds_of(conn, study).await? else {
        return Ok(Round::Handover);
    };
    round_of(sid, &st, &rounds, briefs, conn).await
}

/// `start_round` on a study row as read (`st`) and its rounds.
async fn round_of(
    sid: &str,
    st: &Map<String, Value>,
    rounds: &[Value],
    briefs: &[Value],
    conn: &mut sqlx::PgConnection,
) -> R<Round> {
    let text = |k: &str| st.get(k).and_then(Value::as_str).unwrap_or_default();
    let int = |k: &str| st.get(k).and_then(Value::as_i64).unwrap_or_default();
    let status = text("status");
    if status == "ended" || status == "stopped" {
        return Ok(Round::Refused(not_started(
            "This study has ended, so no more builds start in it.",
        )?));
    }
    let room = int("budget_builds") - int("used_builds");
    if room <= 0 {
        return Ok(Round::Refused(not_started(&format!(
            "The budget of {} builds is used, so no more builds start.",
            int("budget_builds")
        ))?));
    }
    if briefs.is_empty() {
        return Ok(Round::Refused(not_started(
            "A round needs at least one brief.",
        )?));
    }
    // `start_gate.require_study`: the press's grant is for this part's study only (`NotPressed`: no StudyError)
    if status == "waiting_proceed" && text("session_id") != sid {
        return Ok(Round::Refused(failed()?));
    }
    let take = &briefs[..briefs
        .len()
        .min(usize::try_from(room).unwrap_or(usize::MAX))];
    let ceiling = match st.get("user_cells").and_then(Value::as_i64) {
        Some(n) if n != 0 => n,
        _ => match press_study::policy_cells() {
            Some(n) => n,
            None => return Ok(Round::Handover),
        },
    };
    let worker_mode = st.get("worker_mode").cloned().unwrap_or_default();
    let Some(read) = read_briefs(take, &worker_mode, ceiling)? else {
        return Ok(Round::Handover);
    };
    if !press_study::pool_readable(conn).await {
        return Ok(Round::Handover);
    }
    let (owner, org) = press_study::tenant_of(st)?;
    Ok(Round::Start(Box::new(Start {
        id: text("id").to_owned(),
        session: text("session_id").to_owned(),
        name: text("name").to_owned(),
        kind: st.get("kind").cloned().unwrap_or_default(),
        why: String::new(),
        n: i64::try_from(rounds.len()).map_err(|e| e.to_string())? + 1,
        ceiling,
        briefs: read,
        swarm: false,
        owner,
        org,
    })))
}

/// The adding round's reads (`_start_extension`).
async fn extension(sid: &str, study: &str, p: Proposal, conn: &mut sqlx::PgConnection) -> R<Plan> {
    let Ok(got) = version_service_rs::port::added_round(p.payload.clone()) else {
        return Ok(Plan::Refused(failed()?));
    };
    let got = press_study::tuple(&got)?;
    let (Some(Value::Array(adds)), Some(Value::Array(briefs)), Some(cells)) =
        (got.first(), got.get(1), got.get(2))
    else {
        return Err(format!("added_round answered {got:?}"));
    };
    let Some(cells) = cells.as_i64() else {
        return Ok(Plan::Handover);
    };
    if !adds.iter().all(plain_member) {
        return Ok(Plan::Handover);
    }
    // `reopen_study`: `_require`, and one still waiting for its own first Proceed is not reopened (StudyErrors)
    let Some(st) = study_row(conn, study, false).await? else {
        return refused_why(NO_STUDY);
    };
    if st.get("status").and_then(Value::as_str) == Some("waiting_proceed") {
        return refused_why(NOT_REOPENED);
    }
    // (what fails only past the reopen is Python's)
    let adds_v = Value::Array(adds.clone());
    let plan_after = version_service_rs::port::extended(p.payload.clone(), adds_v.clone());
    let plan_holds = plan_after.as_ref().is_ok_and(|pay| {
        pay.get("plan")
            .and_then(Value::as_array)
            .is_some_and(|ms| roles_hold(ms))
    });
    if version_service_rs::port::added_why(adds_v).is_err() || !plan_holds {
        return Ok(Plan::Handover);
    }
    let Some(rounds) = press_study::rounds_of(conn, study).await? else {
        return Ok(Plan::Handover);
    };
    let more = i64::try_from(adds.len()).map_err(|e| e.to_string())?;
    let reopened = reopen_edit(st.clone(), more, cells)?;
    // (`reopen_study` ends with `_as_study(st, rounds)` outside any `try`: a study the contract refuses fails the press
    // past the reopen's write: Python's)
    if press_study::study_dump(&reopened, &rounds).is_err() {
        return Ok(Plan::Handover);
    }
    let round = match round_of(sid, &reopened, &rounds, briefs, conn).await? {
        Round::Handover => return Ok(Plan::Handover),
        Round::Refused(why) => Err(why),
        Round::Start(s) => Ok(s),
    };
    // `study_lead.reopened`'s reads: the study's lead.json and the chat's study_lead.json
    if read_lead(study).await.is_none() {
        return Ok(Plan::Handover);
    }
    let Some(chat) = read_state(&key(sid, "study_lead.json")).await else {
        return Ok(Plan::Handover);
    };
    if !matches!(chat.get("studies"), None | Some(Value::Array(_))) {
        return Ok(Plan::Handover);
    }
    Ok(Plan::Extend(Box::new(Extension {
        proposal: p.id,
        pay: p.payload,
        adds: adds.clone(),
        study: st,
        cells,
        round,
        chat,
    })))
}

/// `reopen_study`'s edit of the study dict: an ended or stopped one runs again, the budget raised by `more`, the cell
/// ceiling raised to `cells` (when given).
fn reopen_edit(mut d: Map<String, Value>, more: i64, cells: i64) -> R<Map<String, Value>> {
    if matches!(
        d.get("status").and_then(Value::as_str),
        Some("ended" | "stopped")
    ) {
        d.insert("status".into(), json!("running"));
        d.insert("ended_at".into(), Value::Null);
        d.insert("ended_hook".into(), json!(false));
    }
    let budget = d
        .get("budget_builds")
        .and_then(Value::as_i64)
        .unwrap_or_default();
    d.insert("budget_builds".into(), json!(budget + more));
    if cells != 0 {
        let had = d.get("user_cells").and_then(Value::as_i64).unwrap_or(0);
        d.insert("user_cells".into(), json!(had.max(cells)));
    }
    Ok(d)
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

/// `_STARTS["family"]` inside the press's grant.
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
    let (n, added) = match got {
        Plan::Handover => return Ok(Outcome::Handover),
        Plan::Refused(why) => return Ok(Outcome::Refused(why)),
        Plan::Family(f) => match start_family(sid, *f).await? {
            Ok(n) => (n, Value::Null),
            Err(why) => return Ok(Outcome::Refused(why)),
        },
        Plan::Extend(e) => match start_extension(sid_text, *e).await? {
            Ok(got) => got,
            Err(why) => return Ok(Outcome::Refused(why)),
        },
    };
    let line = card_view_rs::port::family_line(json!(n), Some(added))?;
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

/// `_names(session_id)`: the part's builds as the picker names them, `{}` when they cannot be read (the ledger is
/// synced on the way, as `alist_builds` syncs it).
async fn names(sid: uuid::Uuid) -> Value {
    let read = async {
        let rows = crate::units::build_ledger_record::builds(sid).await?;
        let rows = crate::units::build_ledger_record::placed(sid, rows).await?;
        build_slots_rs::port::picker_names(Value::Array(rows), None)
    };
    read.await.unwrap_or_else(|e| {
        eprintln!("build names: the builds were not read - session={sid}: {e}");
        json!({})
    })
}

/// `start_family` past its reads: the names (when said), the round, each member's build, the proposal started. The
/// number of members started, or the press's answer when the study engine refused (its credit gate included; nothing
/// of the round written).
async fn start_family(sid: uuid::Uuid, f: Family) -> R<Result<usize, Value>> {
    let names = if f.names {
        Some(names(sid).await)
    } else {
        None
    };
    let mut s = match f.round {
        Ok(s) => s,
        Err(why) => return Ok(Err(why)),
    };
    s.why = version_service_rs::port::family_why(f.pay.clone(), f.members, names)?;
    let builds = match press_study::start_round(&s).await? {
        Ok(builds) => builds,
        Err(why) => return Ok(Err(not_started(&why)?)),
    };
    let mut pay = f.pay;
    let plan = pay
        .get_mut("plan")
        .and_then(Value::as_array_mut)
        .ok_or("a plan that is no list")?;
    for (&i, n) in f.todo.iter().zip(&builds) {
        if let Some(m) = plan.get_mut(i).and_then(Value::as_object_mut) {
            m.insert("build".into(), json!(n));
        }
    }
    let started = f
        .todo
        .iter()
        .filter(|&&i| plan[i].get("build").is_some_and(|b| !b.is_null()))
        .count();
    update_proposal(&f.proposal, &pay).await?;
    Ok(Ok(started))
}

/// `_start_extension` past its reads: the study reopened, the round, each added mesh's build, the lead told, the plan
/// extended, the proposal started. (the meshes started, the roles added), or the press's answer when the study engine
/// refused after the reopen (its credit gate included: the study stays reopened, as in Python).
async fn start_extension(sid_text: &str, e: Extension) -> R<Result<(usize, Value), Value>> {
    let study = e
        .study
        .get("id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    // (a study gone since the plan read it: `_require`'s StudyNotFound, a StudyError `_start_family` says)
    if let Err(why) = reopen(
        &study,
        i64::try_from(e.adds.len()).map_err(|x| x.to_string())?,
        e.cells,
    )
    .await
    {
        return match why.strip_prefix("StudyNotFound: ") {
            Some(why) => Ok(Err(not_started(why)?)),
            None => Err(why),
        };
    }
    let mut s = match e.round {
        Ok(s) => s,
        Err(why) => return Ok(Err(why)),
    };
    let mut adds = e.adds;
    s.why = version_service_rs::port::added_why(Value::Array(adds.clone()))?;
    let builds = match press_study::start_round(&s).await? {
        Ok(builds) => builds,
        Err(why) => return Ok(Err(not_started(&why)?)),
    };
    for (a, n) in adds.iter_mut().zip(&builds) {
        if let Some(a) = a.as_object_mut() {
            a.insert("build".into(), json!(n));
        }
    }
    reopened(sid_text, &study, e.chat).await;

    let pay = version_service_rs::port::extended(e.pay, Value::Array(adds.clone()))?;
    update_proposal(&e.proposal, &pay).await?;
    let started = adds
        .iter()
        .filter(|a| a.get("build").is_some_and(|b| !b.is_null()))
        .count();
    let roles: Vec<Value> = adds
        .iter()
        .map(|a| a.get("role").cloned().unwrap_or_default())
        .collect();
    Ok(Ok((started, Value::Array(roles))))
}

/// `study_service.reopen_study`: under the study's row lock its edit written (`SqlStudyStore.update`), then the study
/// pushed with its rounds.
async fn reopen(study: &str, more: i64, cells: i64) -> R<()> {
    let mut tx = pool()?.begin().await.map_err(col)?;
    let Some(d) = study_row(&mut tx, study, true).await? else {
        return Err("StudyNotFound: That study was not found.".into());
    };
    let d = reopen_edit(d, more, cells)?;
    press_study::write_study(&mut tx, &d).await?;
    tx.commit().await.map_err(col)?;
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let rounds = press_study::rounds_of(&mut conn, study)
        .await?
        .unwrap_or_default();
    drop(conn);
    press_study::push_study(&d, &rounds).await;
    Ok(())
}

/// `study_lead.reopened`: the study's lead state open again for this chat, and the chat's own state listing the study
/// last (the newest 50), each read again here (`chat`: as the plan read it, should it no longer read). Never fails
/// (logged), as Python's caller catches it.
async fn reopened(sid: &str, study: &str, chat: Map<String, Value>) {
    let meta = read_lead(study).await.unwrap_or_default();
    let mut meta = if meta.is_empty() {
        let mut m = Map::new();
        m.insert("session_id".into(), json!(sid));
        m.insert("woken".into(), json!([]));
        m
    } else {
        meta
    };
    meta.insert("session_id".into(), json!(sid));
    meta.insert("closed".into(), json!(false));
    meta.insert("replaced".into(), json!(false));
    meta.shift_remove("stopped_by_user");
    let lead = format!("studies/{study}/lead.json");
    if let Err(e) = press_study::write_json(&lead, &Value::Object(meta)).await {
        return eprintln!("versions: family {study} was not marked open for its lead: {e}");
    }
    let mut state = read_state(&key(sid, "study_lead.json"))
        .await
        .unwrap_or(chat);
    let listed = state.entry("studies").or_insert_with(|| json!([])).clone();
    state.entry("pending").or_insert_with(|| json!([]));
    let mut studies: Vec<Value> = listed
        .as_array()
        .into_iter()
        .flatten()
        .filter(|s| s.as_str() != Some(study))
        .cloned()
        .collect();
    studies.push(json!(study));
    let from = studies.len().saturating_sub(50);
    state.insert("studies".into(), Value::Array(studies.split_off(from)));
    if let Err(e) =
        press_study::write_json(&key(sid, "study_lead.json"), &Value::Object(state)).await
    {
        eprintln!("versions: family {study} was not marked open for its lead: {e}");
    }
}

/// `SqlStore.update_proposal(id, status="started", payload=pay, updated_at=now)`.
async fn update_proposal(id: &str, pay: &Value) -> R<()> {
    sqlx::query(
        "UPDATE version_proposals SET status = 'started', payload = $2::jsonb, updated_at = $3 \
         WHERE version_proposals.id = $1",
    )
    .bind(id)
    .bind(stored_json::dumps(&stored_json::from_port(pay.clone())))
    .bind(chrono::Utc::now())
    .execute(pool()?)
    .await
    .map_err(col)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_reopen_edits_as_reopen_study_does() {
        let d = json!({"status": "ended", "ended_at": "2026-12-23T08:00:00Z", "ended_hook": true,
                       "budget_builds": 6, "user_cells": 400000});
        let got = reopen_edit(d.as_object().cloned().unwrap_or_default(), 2, 3_000_000)
            .unwrap_or_default();
        assert_eq!(
            Value::Object(got),
            json!({"status": "running", "ended_at": null, "ended_hook": false, "budget_builds": 8,
                   "user_cells": 3_000_000})
        );
        let d = json!({"status": "running", "budget_builds": 5, "user_cells": null});
        let got = reopen_edit(d.as_object().cloned().unwrap_or_default(), 1, 0).unwrap_or_default();
        assert_eq!(
            Value::Object(got),
            json!({"status": "running", "budget_builds": 6, "user_cells": null})
        );
    }

    #[test]
    fn roles_that_cannot_key_the_answer_are_pythons() {
        assert!(roles_hold(&[
            json!({"role": "coarse"}),
            json!({"role": 5}),
            json!({"role": null})
        ]));
        assert!(!roles_hold(&[
            json!({"role": "coarse"}),
            json!({"scale": 1.0})
        ]));
        assert!(!roles_hold(&[json!({"role": ["coarse"]})]));
        assert!(odd_dicts(
            &json!({"commands": [{"$object": "X", "attrs": {}}]})
        ));
        assert!(!odd_dicts(&json!({"commands": [{"$object": {"a": 1}}]})));
    }
}
