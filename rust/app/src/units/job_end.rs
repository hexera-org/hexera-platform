//! What follows a cancel's commit for a job of a part (`application/job_cancel.py`, after the outbox delivery):
//!
//! - `engineer_followup.after_run`: the run's "over" mark, then the messages sent during the run that no build took up
//!   (the engineer record's untaken notes and the mid-run slots) claimed for Opus or the card, then the "settled" mark;
//! - `ws_registry.job_ended`: the `job_end` hooks in module order: `builds.write_build_at_job_end`
//!   (`build_ledger_db.record_job_end`, with the job's workspace record: cancel_workspace.rs), `card_repair.
//!   repair_card_after_refused_cad` (`card_rule.front` and `repair_again`), `checks_compare._on_job_end`
//!   (`measure_build`: the build's facts from its viewer payload, its light grid and spreads (cancel_measures.rs), then
//!   `build_checks.check_build`) and `stage_views_hook.stage_views_done` (it joins the view threads this process
//!   started; the API process starts none).
//!
//! Rust takes such a cancel only when every step is one it does exactly, decided before anything is counted and again
//! under the row lock (`decide`): the part's id is a canonical UUID; the job's workspace folder, when this process sees
//! one, is one `cancel_workspace::read` reads (no links, no step log without step times, no two newest files at one
//! time); its viewer payload, when it has one, is one `cancel_measures::decide` takes (JSON it reads or knows Python
//! refuses; a grid past the cap only with the geometry service set); the part's check list is a list of dicts, or one
//! that `dict(c)` raises on (then Hexera's defaults); and the follow-up's messages are ones `cancel_followup.rs` takes
//! up exactly (none left to claim; or, on a part with no engineer record, claimed and put on the card of a route with
//! no Opus path, the line kept in the chat). Asking Opus about them (`engineer_chat.ask`) stays Python's.

use std::io::Read;

use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::stored_json;
use crate::units::build_ledger_record::{self as ledger, job_fields, sync_in};
use crate::units::version_service::py_eq;

/// `engineer/record.MAX_SLOTS` is a backstop never reached; past this many slots the follow-up is left to Python.
const SLOTS_READ: usize = 10_000;
/// The most of a record's `session.json` read here (a larger one is Python's).
const SESSION_BYTES: u64 = 64 * 1024 * 1024;
/// `after_run`'s leftover messages: claimed, and put on the card of a route with no Opus path.
#[path = "cancel_followup.rs"]
mod followup;
/// `measure_build`'s measures from the job's viewer payload.
#[path = "cancel_measures.rs"]
mod measures;
/// `record_job_end`'s workspace record.
#[path = "cancel_workspace.rs"]
mod workspace_record;

/// Anywhere in `v`: a text holding half of a surrogate pair, an int past 64 bits, or a float of 2**63 or more (jsonb
/// writes it back as such an int).
fn odd_value(v: &Value) -> bool {
    match v {
        Value::Array(items) => items.iter().any(odd_value),
        Value::Object(m)
            if m.len() == 1 && (m.contains_key("$utf16") || m.contains_key("$int")) =>
        {
            true
        }
        Value::Object(m) => m.keys().any(|k| k.starts_with("$utf16")) || m.values().any(odd_value),
        Value::Number(n) => n.is_f64() && n.as_f64().is_some_and(|x| x.abs() >= 2f64.powi(63)),
        _ => false,
    }
}

/// `workspace_record.read` off the async workers (it lists the job's folder).
async fn read_workspace(ws: std::path::PathBuf) -> Option<workspace_record::Record> {
    tokio::task::spawn_blocking(move || workspace_record::read(&ws))
        .await
        .ok()
        .flatten()
}

fn col(e: sqlx::Error) -> String {
    e.to_string()
}

/// A part's id as Rust takes it: the canonical lowercase hyphenated form (`uuid.UUID(sid)` reads other spellings,
/// and the ledger's sync matches payloads by the canonical one: those stay Python's).
fn canonical(sid: &str) -> Option<uuid::Uuid> {
    uuid::Uuid::parse_str(sid)
        .ok()
        .filter(|u| u.hyphenated().to_string() == sid)
}

/// `build_ledger_db.job_workspace(job_id)`: `settings/runtime.WORKSPACE_BASE` (the working directory's `./workspaces`
/// by default) and the job's id. None for a base Python expands from the home folder.
fn workspace(job_id: &str) -> Option<std::path::PathBuf> {
    let base = crate::python_api::optional_env("WORKSPACE_BASE", "./workspaces");
    if base.starts_with('~') {
        return None;
    }
    let base = std::path::Path::new(&base);
    let base = if base.is_absolute() {
        base.to_path_buf()
    } else {
        std::env::current_dir().ok()?.join(base)
    };
    Some(base.join(job_id))
}

/// Whether Rust does the whole follow-up of this job's cancel (see the module's head). Err where a read failed: the
/// cancel is then Python's too.
pub(super) async fn decide(
    pool: &sqlx::PgPool,
    job_id: uuid::Uuid,
    sid: &str,
) -> Result<bool, String> {
    let Some(part) = canonical(sid) else {
        return Ok(false);
    };
    let job = job_id.hyphenated().to_string();
    // `workspace_record`: a job folder this process can see gives the ledger row more facts (the engineer's build file,
    // the step times, the mesh quality), read here as Python reads it unless it is Python's (cancel_workspace.rs)
    let Some(ws) = workspace(&job) else {
        return Ok(false);
    };
    match read_workspace(ws).await {
        // (a value the ledger would give back otherwise than written: a text with half a surrogate pair, which the
        // database refuses, or a number read back rounded)
        Some(rec)
            if ![&rec.engineer, &rec.quality]
                .into_iter()
                .flatten()
                .any(odd_value) => {}
        _ => return Ok(false),
    }
    // `measure_build`'s measures from a viewer payload (cancel_measures.rs)
    if !measures::decide(pool, job_id).await? {
        return Ok(false);
    }
    // `apart_checks`: `[dict(c) for c in row.checks or []]`, taken here only when that is a list of dicts
    let checks: Option<Option<String>> = sqlx::query_scalar(
        "SELECT checks::text FROM part_check_lists WHERE part_check_lists.session_id = $1",
    )
    .bind(part)
    .fetch_optional(pool)
    .await
    .map_err(col)?;
    if let Some(Some(text)) = checks {
        match stored_json::loads_for_ports(text.as_bytes()).map(|v| own_checks(&v)) {
            Some(Own::Dicts | Own::Raises) => {}
            Some(Own::Python) | None => return Ok(false),
        }
    }
    // `after_run`'s leftover messages (cancel_followup.rs)
    followup::plan(pool, job_id, sid)
        .await
        .map(|p| !matches!(p, followup::Plan::Python))
}

/// What `[dict(c) for c in row.checks or []]` (`apart_checks`) makes of a part's stored check list.
enum Own {
    /// Every item is a dict (or there are none).
    Dicts,
    /// `dict(c)` raises on an item (or the list is no list to iterate): `specs_for` logs it and takes none.
    Raises,
    /// Every item converts, some from pairs (`dict([["field", "cells"], ...])`) or an empty text: Python's.
    Python,
}

/// Python's own type of a value as the ports hand it over: (is a dict, is a str, its text when plain).
fn kind_of(v: &Value) -> (&'static str, Option<&str>) {
    match v {
        Value::Null | Value::Bool(_) | Value::Number(_) => ("scalar", None),
        Value::String(s) => ("str", Some(s.as_str())),
        Value::Array(_) => ("list", None),
        Value::Object(m) => match m.iter().next().filter(|_| m.len() == 1) {
            Some((k, Value::Object(_))) if k == "$object" => ("dict", None),
            Some((k, _)) if k == "$int" || k == "$num" => ("scalar", None),
            Some((k, _)) if k == "$utf16" => ("other", None),
            _ => ("dict", None),
        },
    }
}

/// `own_checks`: the module's `Own` for a stored check list (read as the ports read it).
fn own_checks(checks: &Value) -> Own {
    if !py_compat::truthy(checks) {
        return Own::Dicts;
    }
    // `dict(c)` of one item: Ok(true) a dict, Ok(false) one made from pairs, Err(true) raises, Err(false) not modelled
    let one = |c: &Value| -> Result<bool, bool> {
        match kind_of(c) {
            ("dict", _) => Ok(true),
            ("scalar", _) => Err(true),
            ("str", Some("")) => Ok(false),
            ("str", _) => Err(true),
            ("list", _) => {
                for pair in c.as_array().into_iter().flatten() {
                    // each element a sequence of two: a text of two characters, a list of two whose first is hashable,
                    // a dict of two keys
                    let fits = match kind_of(pair) {
                        ("str", Some(t)) => t.chars().count() == 2,
                        ("list", _) => pair.as_array().is_some_and(|p| {
                            p.len() == 2 && matches!(kind_of(&p[0]).0, "scalar" | "str" | "other")
                        }),
                        ("dict", _) => {
                            let inner = pair
                                .get("$object")
                                .filter(|_| pair.as_object().is_some_and(|m| m.len() == 1));
                            inner
                                .unwrap_or(pair)
                                .as_object()
                                .is_some_and(|m| m.len() == 2)
                        }
                        ("other", _) => return Err(false),
                        _ => false,
                    };
                    if !fits {
                        return Err(true);
                    }
                }
                Ok(false)
            }
            _ => Err(false),
        }
    };
    let items: Vec<Value> = match kind_of(checks) {
        ("list", _) => checks.as_array().cloned().unwrap_or_default(),
        // `for c in "text"`: its characters; `for c in {...}`: its keys
        ("str", Some(t)) => t.chars().map(|c| Value::String(c.to_string())).collect(),
        ("dict", _) => {
            let m = checks
                .get("$object")
                .and_then(Value::as_object)
                .filter(|_| checks.as_object().is_some_and(|m| m.len() == 1))
                .or_else(|| checks.as_object());
            m.into_iter()
                .flatten()
                .map(|(k, _)| Value::String(k.clone()))
                .collect()
        }
        ("scalar", _) => return Own::Raises,
        _ => return Own::Python,
    };
    let mut all_dicts = true;
    let mut modelled = true;
    for c in &items {
        match one(c) {
            Err(true) => return Own::Raises,
            Err(false) => modelled = false,
            Ok(d) => all_dicts &= d,
        }
    }
    if modelled && all_dicts {
        Own::Dicts
    } else {
        Own::Python
    }
}

/// `str.isspace()` of one character, as `str.strip()` takes it.
fn py_space(c: char) -> bool {
    matches!(
        c,
        '\t' | '\n'
            | '\u{0b}'
            | '\u{0c}'
            | '\r'
            | '\u{1c}'..='\u{1f}'
            | ' '
            | '\u{85}'
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

/// `str(note.get("id"))` for the ids Rust takes; None for any other (the follow-up is then Python's).
fn note_id(note: &Map<String, Value>) -> Option<String> {
    match note.get("id") {
        None | Some(Value::Null) => Some("None".into()),
        Some(Value::String(s)) => Some(s.clone()),
        Some(Value::Bool(b)) => Some(if *b { "True" } else { "False" }.into()),
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => Some(n.to_string()),
        Some(_) => None,
    }
}

/// Whether `after_run` could claim one of the part's leftover messages, read wider than it reads them: every untaken
/// note with words of the record's `session.json` (any member of that name) and of every slot from the first, whatever
/// its `about`. A message is claimable when nobody has claimed it (`claim/<id>.json` absent). Ok(true) also for anything
/// read here that is not as `engineer/record` writes it.
async fn claimable(sid: &str) -> Result<bool, String> {
    let midrun = |name: String| artifact_keys_rs::port::engineer_midrun_key(sid.to_owned(), name);
    let mut notes: Vec<Value> = Vec::new();
    let record = artifact_keys_rs::port::engineer_record_key(sid.to_owned())?;
    if crate::storage::exists(&record).await? {
        let raw = crate::storage::get_bytes(&record).await?;
        let Some(sessions) = session_files(&raw) else {
            return Ok(true);
        };
        for text in sessions {
            let Some(s) = stored_json::loads(&text) else {
                return Ok(true);
            };
            let Some(s) = stored_json::dict(&s) else {
                return Ok(true);
            };
            // `_take_midrun` reads the slots from `int(s.get("midrun_slot_clean") or 0)`: one before the first is not
            // read here
            match s.get("midrun_slot_clean") {
                None | Some(Value::Null | Value::Bool(false)) => {}
                Some(Value::Number(n)) if n.as_u64().is_some() => {}
                Some(_) => return Ok(true),
            }
            match s.get("midrun") {
                None | Some(Value::Null) => {}
                Some(Value::Array(items)) => notes.extend(items.iter().cloned()),
                Some(v) if !py_compat::truthy(v) => {}
                Some(_) => return Ok(true),
            }
        }
    }
    for n in 0..=SLOTS_READ {
        if n == SLOTS_READ {
            return Ok(true);
        }
        let key = midrun(format!("slot/{n:06}.json"))?;
        if !crate::storage::exists(&key).await? {
            break;
        }
        let Some(note) = stored_json::loads(&crate::storage::get_bytes(&key).await?) else {
            return Ok(true);
        };
        notes.push(note);
    }
    for note in &notes {
        let Some(n) = stored_json::dict(note) else {
            return Ok(true);
        };
        if n.get("taken").is_some_and(py_compat::truthy) {
            continue;
        }
        // `str(n.get("words") or "").strip()`
        match n.get("words") {
            None => continue,
            Some(w) if !py_compat::truthy(w) => continue,
            Some(Value::String(w)) if w.chars().all(py_space) => continue,
            Some(_) => {}
        }
        let Some(id) = note_id(n) else {
            return Ok(true);
        };
        if !crate::storage::exists(&midrun(format!("claim/{id}.json"))?).await? {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Every `session.json` member of a stored record (`tarfile` "w:gz", `engineer/record.pack`), read as far as a plain
/// archive goes; None for anything else in it (a global or broken header, a number in base 256, a short read).
fn session_files(raw: &[u8]) -> Option<Vec<Vec<u8>>> {
    let mut tar = flate2::read::MultiGzDecoder::new(raw);
    let mut out = Vec::new();
    let mut next_name: Option<String> = None;
    loop {
        let mut head = [0u8; 512];
        tar.read_exact(&mut head).ok()?;
        if head.iter().all(|b| *b == 0) {
            return Some(out);
        }
        let field = |a: usize, b: usize| {
            let f = &head[a..b];
            let end = f.iter().position(|x| *x == 0).unwrap_or(f.len());
            String::from_utf8_lossy(&f[..end]).into_owned()
        };
        let octal = |a: usize, b: usize| -> Option<u64> {
            if head[a] & 0x80 != 0 {
                return None;
            }
            let t = field(a, b);
            let t = t.trim_matches(|c| c == ' ' || c == '\0');
            if t.is_empty() {
                return Some(0);
            }
            u64::from_str_radix(t, 8).ok()
        };
        let sum: u64 = head
            .iter()
            .enumerate()
            .map(|(i, b)| {
                if (148..156).contains(&i) {
                    32
                } else {
                    u64::from(*b)
                }
            })
            .sum();
        if octal(148, 156)? != sum {
            return None;
        }
        let size = octal(124, 136)?;
        let kind = head[156];
        let mut name = field(0, 100);
        if &head[257..262] == b"ustar" && head[262] == 0 {
            let prefix = field(345, 500);
            if !prefix.is_empty() {
                name = format!("{prefix}/{name}");
            }
        }
        if let Some(long) = next_name.take() {
            name = long;
        }
        let padded = size.div_ceil(512) * 512;
        let wanted = match kind {
            b'x' | b'L' => true,
            // `TarInfo.isreg()`: REGTYPE, AREGTYPE and CONTTYPE (GNU sparse members are not read here)
            b'0' | 0 | b'7' => name.rsplit('/').next() == Some("session.json"),
            b'g' | b'S' => return None,
            _ => false,
        };
        if wanted && size > SESSION_BYTES {
            return None;
        }
        if wanted {
            let mut data = vec![0u8; usize::try_from(size).ok()?];
            tar.read_exact(&mut data).ok()?;
            std::io::copy(&mut (&mut tar).take(padded - size), &mut std::io::sink()).ok()?;
            match kind {
                b'x' => {
                    // pax records: "<len> <key>=<value>\n"; the member's path, when one is given
                    let text = String::from_utf8(data).ok()?;
                    let mut rest = text.as_str();
                    while !rest.is_empty() {
                        let (len, _) = rest.split_once(' ')?;
                        let len: usize = len.parse().ok()?;
                        let rec = rest.get(..len)?;
                        rest = &rest[len..];
                        let (_, kv) = rec.split_once(' ')?;
                        let (k, v) = kv.strip_suffix('\n')?.split_once('=')?;
                        if k == "path" {
                            next_name = Some(v.to_owned());
                        }
                    }
                }
                b'L' => {
                    let end = data.iter().position(|x| *x == 0).unwrap_or(data.len());
                    next_name = Some(String::from_utf8_lossy(&data[..end]).into_owned());
                }
                _ => out.push(data),
            }
        } else {
            let skipped = std::io::copy(&mut (&mut tar).take(padded), &mut std::io::sink()).ok()?;
            if skipped != padded {
                return None;
            }
        }
    }
}

// ------------------------------------------------------------------------------------------- after the commit

/// The job's row as `after_run` reads it: status, dispatch payload, owner, and the moment of the read.
type JobAfter = (
    String,
    Option<String>,
    String,
    chrono::DateTime<chrono::Utc>,
);

/// `engineer_followup.after_run(job_id)` for a job `decide` took: the "over" mark, nothing claimed (none was left to
/// claim), the "settled" mark. Never fails: a step that fails is logged, as Python logs it.
pub(super) async fn after_run(pool: &sqlx::PgPool, job_id: uuid::Uuid) {
    let job = job_id.hyphenated().to_string();
    // `_job(db, job_id)`: the row as it stands after the commit
    let row: Result<Option<JobAfter>, String> = sqlx::query_as(
        "SELECT simulation_jobs.status::text, simulation_jobs.dispatch_payload::text, simulation_jobs.owner_id, now() \
         FROM simulation_jobs WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(col);
    let (status, payload, owner, began) = match row {
        Ok(Some(row)) => row,
        Ok(None) => return,
        Err(e) => {
            return eprintln!(
                "engineer followup: the messages sent during job {job} were not taken up ({e})"
            );
        }
    };
    let payload = payload
        .and_then(|t| stored_json::loads_for_ports(t.as_bytes()))
        .unwrap_or(Value::Null);
    let sid = cancel_record_rs::port::part_of(payload).unwrap_or_default();
    if sid.is_empty() || !matches!(status.as_str(), "succeeded" | "failed" | "cancelled") {
        return;
    }
    let mark = |name: &str| {
        artifact_keys_rs::port::engineer_midrun_key(sid.clone(), format!("{name}/{job}.json"))
    };
    let body = stored_json::dumps(&json!({ "job": job })).into_bytes();
    // `REC.mark_run_over`
    let over = match mark("over") {
        Ok(key) => crate::storage::put_bytes(&key, body.clone(), "application/json").await,
        Err(e) => Err(e),
    };
    match over {
        // (inside the `try`: a mark that fails ends the follow-up there, nothing claimed)
        Err(e) => {
            eprintln!(
                "engineer followup: the messages sent during job {job} were not taken up ({e})"
            );
        }
        // `leftovers`, `claim_midrun` and what follows (cancel_followup.rs), read again as decided before the cancel
        // was counted and under the row lock (what changed since is said loudly there); `began`: the moment Python's
        // own transaction starts (its first read of the job), which its `updated_at = now()` writes
        Ok(()) => followup::take_up(pool, job_id, &sid, &owner, began).await,
    }
    // `REC.mark_settled`, in the finally
    let settled = match mark("settled") {
        Ok(key) => crate::storage::put_bytes(&key, body, "application/json").await,
        Err(e) => Err(e),
    };
    if let Err(e) = settled {
        eprintln!("engineer followup: job {job} was not marked settled ({e})");
    }
}

/// `ws_registry.job_ended(job_id, part_id)`: each `job_end` hook in module order; one that fails is logged and
/// skipped.
pub(super) async fn job_ended(pool: &sqlx::PgPool, job_id: uuid::Uuid, sid: &str) {
    if sid.is_empty() {
        return;
    }
    let hooks = [
        (
            "builds",
            "write_build_at_job_end",
            record_job_end(pool, job_id, sid).await,
        ),
        (
            "card_repair",
            "repair_card_after_refused_cad",
            card_repair(pool, job_id, sid).await,
        ),
        (
            "checks_compare",
            "_on_job_end",
            measure_build(pool, sid, job_id).await,
        ),
    ];
    for (module, name, got) in hooks {
        if let Err(e) = got {
            eprintln!(
                "ws_registry: the job_end hook meshpipeline.engineer.ws_tools.{module}.{name} failed and was skipped ({e})"
            );
        }
    }
    // stage_views_hook.stage_views_done: `wait(job_id)` joins the view threads this process started for the job; the
    // API process starts none
}

/// A dict as the ports hand one over (one of the document's own that reads like a marker arrives wrapped).
fn own_dict(v: &Value) -> Option<&Map<String, Value>> {
    match v.as_object() {
        Some(m) if m.len() == 1 => match m.get("$object") {
            Some(Value::Object(inner)) => Some(inner),
            _ => stored_json::dict(v),
        },
        _ => stored_json::dict(v),
    }
}

/// A value a port hands back with its dict wrapped (`{"$object": ...}`), unwrapped.
fn unwrapped(v: Value) -> Value {
    match v {
        Value::Object(mut m) if m.len() == 1 && m.contains_key("$object") => {
            m.remove("$object").unwrap_or_default()
        }
        other => other,
    }
}

/// A stored JSON value as a port reads it.
fn ported(v: &Value) -> Value {
    stored_json::loads_for_ports(stored_json::dumps(v).as_bytes()).unwrap_or(Value::Null)
}

/// Python's `==` between a column as flushed and the value set on it (SQLAlchemy writes only a changed column).
fn same(old: &Value, new: &Value) -> bool {
    let plain = |v: &Value| {
        stored_json::loads(stored_json::dumps(&stored_json::from_port(v.clone())).as_bytes())
    };
    match (plain(old), plain(new)) {
        (Some(a), Some(b)) => py_eq(&a, &b),
        _ => false,
    }
}

/// `build_ledger_db.record_job_end(job_id, session_id)`: the job's workspace record read first, then in one
/// transaction the job read, the part synced, then the job's row given its final status, engine, times, facts, steps,
/// tries and summary, and marked final.
async fn record_job_end(pool: &sqlx::PgPool, job_id: uuid::Uuid, sid: &str) -> Result<(), String> {
    // `rec = workspace_record(workspace or job_workspace(job_id))`, read before the job (decided readable before the
    // cancel was counted; a folder that changed since into one Rust does not read is said loudly and read as empty)
    let ws = workspace(&job_id.hyphenated().to_string());
    let rec = match ws {
        Some(ws) => read_workspace(ws).await,
        None => None,
    };
    let rec = rec.unwrap_or_else(|| {
        eprintln!(
            "build ledger: the workspace record of job {job_id} changed since the cancel was decided and was not read here"
        );
        workspace_record::Record::default()
    });
    let eng = rec.engineer.clone();
    let mut tx = pool.begin().await.map_err(col)?;
    let job = sqlx::query(
        "SELECT simulation_jobs.id, simulation_jobs.status::text AS status, simulation_jobs.dispatch_payload, \
         simulation_jobs.final_result, simulation_jobs.started_at, simulation_jobs.created_at, simulation_jobs.ended_at, \
         simulation_jobs.pipeline_dispatch_state FROM simulation_jobs WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(job) = job else {
        return tx.commit().await.map_err(col);
    };
    let payload: Option<Value> = job.try_get("dispatch_payload").map_err(col)?;
    let part = canonical(sid).ok_or("ValueError: badly formed hexadecimal UUID string")?;
    let Some(rows) = sync_in(&mut tx, part).await? else {
        return tx.commit().await.map_err(col);
    };
    let Some(row) = rows.iter().find(|r| r.job_id == Some(job_id)) else {
        return tx.commit().await.map_err(col);
    };
    let fr: Option<Value> = job
        .try_get::<Option<Value>, _>("final_result")
        .map_err(col)?
        .filter(|v| stored_json::dict(v).is_some())
        .map(|v| ported(&v));
    let f = job_fields(&job)?;
    let facts = if f.status == "building" {
        json!({})
    } else {
        unwrapped(build_ledger_record_rs::port::facts_of(
            eng.clone(),
            fr.clone(),
            rec.quality.clone(),
            f.facts.get("seconds").cloned(),
        )?)
    };
    // {**R.clean_facts(row.facts), **facts}
    let mut merged = match unwrapped(build_ledger_record_rs::port::clean_facts(Some(ported(
        &row.facts,
    )))?) {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    if let Value::Object(m) = facts {
        merged.extend(m);
    }
    let merged = Value::Object(merged);
    let purpose = payload
        .as_ref()
        .and_then(stored_json::dict)
        .and_then(|p| p.get("purpose"))
        .filter(|v| py_compat::truthy(v))
        .map(py_compat::to_str)
        .unwrap_or_default();
    // `or bool((eng or {}).get("flow"))`
    let flow = purpose.ends_with("_cfd")
        || eng
            .as_ref()
            .and_then(own_dict)
            .and_then(|e| e.get("flow"))
            .is_some_and(py_compat::truthy);
    let steps = Value::Array(build_ledger_record_rs::port::steps_of(
        rec.stages.clone(),
        Some(json!(flow)),
        None,
    )?);
    let tries = build_ledger_record_rs::port::tries_of(eng.clone())?;
    // `f["engine"] or str((eng or {}).get("engine") or "")[:32]`
    let engine = if f.engine.is_empty() {
        eng.as_ref()
            .and_then(own_dict)
            .and_then(|e| e.get("engine"))
            .filter(|v| py_compat::truthy(v))
            .map(|v| py_compat::to_str(v).chars().take(32).collect())
            .unwrap_or_default()
    } else {
        f.engine.clone()
    };
    let summary = build_ledger_record_rs::port::summary_of(f.status.clone(), merged.clone(), fr)?;
    // the columns that differ from the row as the sync flushed it, in the model's order
    let mut sets: Vec<(&str, Value)> = Vec::new();
    if row.status != f.status {
        sets.push(("status", json!(f.status)));
    }
    if row.engine != engine {
        sets.push(("engine", json!(engine)));
    }
    let started_changed = row.started_at != f.started_at;
    let ended_changed = row.ended_at != f.ended_at;
    if !same(&row.facts, &merged) {
        sets.push(("facts", merged));
    }
    if !same(&row.steps, &steps) {
        sets.push(("steps", steps));
    }
    if !tries.is_empty() && !same(&row.tries, &Value::Array(tries.clone())) {
        sets.push(("tries", Value::Array(tries)));
    }
    if row.summary != summary {
        sets.push(("summary", json!(summary)));
    }
    let final_ = f.status != "building" && !row.final_;
    if sets.is_empty() && !started_changed && !ended_changed && !final_ {
        return tx.commit().await.map_err(col);
    }
    let mut cols: Vec<String> = Vec::new();
    let mut n = 1;
    for (c, _) in &sets {
        n += 1;
        let cast = if matches!(*c, "facts" | "steps" | "tries") {
            "::jsonb"
        } else {
            ""
        };
        cols.push(format!("{c} = ${n}{cast}"));
    }
    if started_changed {
        n += 1;
        cols.push(format!("started_at = ${n}"));
    }
    if ended_changed {
        n += 1;
        cols.push(format!("ended_at = ${n}"));
    }
    if final_ {
        cols.push("final = true".into());
    }
    let sql = format!(
        "UPDATE part_builds SET {}, updated_at = now() WHERE part_builds.id = $1",
        cols.join(", ")
    );
    let mut q = sqlx::query(&sql).bind(row.id);
    for (c, v) in sets {
        q = if matches!(c, "facts" | "steps" | "tries") {
            q.bind(stored_json::dumps(&stored_json::from_port(v)))
        } else {
            q.bind(v.as_str().unwrap_or_default().to_owned())
        };
    }
    if started_changed {
        q = q.bind(f.started_at);
    }
    if ended_changed {
        q = q.bind(f.ended_at);
    }
    q.execute(&mut *tx).await.map_err(col)?;
    tx.commit().await.map_err(col)
}

/// `card_rule.front(session_id)` (as `units/card_view.rs` reads it): the part's card record as today's card; Null for
/// none or one that cannot be read.
async fn front(sid: &str) -> Result<Value, String> {
    let raw = crate::storage::get_bytes(&format!("sessions/{sid}/engineer/front_card.json"))
        .await
        .ok()
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    let got = card_rules_rs::port::as_front(json!(sid), raw)?;
    if got.is_null() {
        return Ok(got);
    }
    match card_older_rs::port::card(got) {
        Ok(card) => Ok(card.unwrap_or(Value::Null)),
        Err(e) => {
            eprintln!("card rule: the kept card was not read - session={sid}: {e}");
            Ok(Value::Null)
        }
    }
}

/// `card_rule.push_changed` (as `units/card_view.rs` sends it): one `live_card` event on the conversation's channel.
async fn push_changed(sid: &str) {
    let row = match front(sid).await {
        Ok(row) if !row.is_null() => row,
        Ok(_) => json!({}),
        Err(e) => return eprintln!("card rule: the card's push failed - session={sid}: {e}"),
    };
    let got = card_rules_rs::port::changed_push(row)
        .and_then(|body| chat_push_payloads_rs::port::event_payload(json!("live_card"), body));
    let got = match got {
        Ok(None) => {
            return eprintln!(
                "chat push: a live_card event was not sent (a field the socket does not forward) - session={sid}"
            );
        }
        Ok(Some(got)) => got,
        Err(e) => return eprintln!("card rule: the card's push failed - session={sid}: {e}"),
    };
    let body = stored_json::dumps(&stored_json::from_port(got));
    let sent = async {
        let client = redis::Client::open(crate::python_api::optional_env(
            "REDIS_URL",
            "redis://localhost:6379/0",
        ))
        .map_err(|e| e.to_string())?;
        let mut conn = client
            .get_multiplexed_async_connection()
            .await
            .map_err(|e| e.to_string())?;
        redis::cmd("PUBLISH")
            .arg(format!("chat:{sid}:live"))
            .arg(body)
            .query_async::<i64>(&mut conn)
            .await
            .map_err(|e| e.to_string())
    };
    if let Err(e) = sent.await {
        eprintln!("chat push: live_card event not sent - session={sid}: {e}");
    }
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `card_repair.repair_card_after_refused_cad`: the card Opus sent to repair (its `repair_next`) comes back waiting
/// with repair chosen (`card_rule.repair_again`). A cancelled run's record names no failure, so the refused-CAD branch
/// never applies to it.
async fn card_repair(pool: &sqlx::PgPool, job_id: uuid::Uuid, sid: &str) -> Result<(), String> {
    let job: Option<Option<Value>> = sqlx::query_scalar(
        "SELECT simulation_jobs.final_result FROM simulation_jobs WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(col)?;
    let Some(fr) = job else {
        return Ok(());
    };
    let card = front(sid).await?;
    let asked = stored_json::dict(&card)
        .and_then(|c| c.get("repair_next"))
        .filter(|v| py_compat::truthy(v))
        .map(py_compat::to_str)
        .unwrap_or_default();
    if asked.is_empty() {
        let refused = fr
            .as_ref()
            .and_then(stored_json::dict)
            .and_then(|f| f.get("failure_category"))
            .is_some_and(|c| c == "input_rejected");
        if refused {
            return Err("a cancelled run's record names a refused CAD".into());
        }
        return Ok(());
    }
    // `CR.repair_again(sid, asked, job_id=str(job_id))`
    let job = job_id.hyphenated().to_string();
    let row = front(sid).await?;
    let row = card_rules_rs::port::again_row(
        (!row.is_null()).then_some(row),
        json!(asked),
        Some(json!(job)),
        json!(now()),
    )?;
    if row.is_null() {
        return Ok(());
    }
    let body = stored_json::dumps(&stored_json::from_port(row.clone()));
    if let Err(e) = crate::storage::put_bytes(
        &format!("sessions/{sid}/engineer/front_card.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
        return Ok(());
    }
    push_changed(sid).await;
    eprintln!(
        "card rule: card {} is back as revision {} with repair chosen ({asked}) - session={sid}",
        py_compat::to_str(&row["id"]),
        py_compat::to_str(&row["revision"])
    );
    eprintln!("card repair: Opus sent job {job}'s CAD to repair; its card is back - session={sid}");
    Ok(())
}

/// `checks_compare.measure_build(session_id, job_id)`: the build of the part that has this job, the measures from its
/// viewer payload (cancel_measures.rs), then its check list (`build_checks.check_build`).
async fn measure_build(pool: &sqlx::PgPool, sid: &str, job_id: uuid::Uuid) -> Result<(), String> {
    let job = job_id.hyphenated().to_string();
    let job = job.as_str();
    let part = canonical(sid).ok_or("ValueError: badly formed hexadecimal UUID string")?;
    let mut number = None;
    for b in ledger::builds(part).await? {
        let of = b
            .get("job_id")
            .filter(|v| py_compat::truthy(v))
            .map(py_compat::to_str);
        if of.as_deref() == Some(job) {
            number = b.get("number").and_then(Value::as_i64);
        }
    }
    let Some(number) = number else {
        return Ok(());
    };
    // the facts, the light grid and the spreads from the job's viewer payload: a step that raises is logged and the
    // checks are still written
    if let Err(e) = measures::measures(pool, part, number, job_id).await {
        eprintln!("build measures not read - session={sid} job={job} ({e})");
    }
    if let Err(e) = check_build(pool, part, number).await {
        eprintln!("checks not written - session={sid} build={number} ({e})");
    }
    Ok(())
}

/// `build_checks.check_build(session_id, number)`: the build's check list worked out from its facts and written into
/// its ledger row. Err where Python logs and returns None.
async fn check_build(pool: &sqlx::PgPool, part: uuid::Uuid, number: i64) -> Result<(), String> {
    // `L.get_build`: the part synced again, the build with that number
    let Some(b) = ledger::builds(part)
        .await?
        .into_iter()
        .find(|b| b.get("number").and_then(Value::as_i64) == Some(number))
    else {
        return Ok(());
    };
    // `specs_for` -> `L.part_checks`: the part's own list ([] when it cannot be read)
    let own: Result<Option<Option<String>>, String> = sqlx::query_scalar(
        "SELECT checks::text FROM part_check_lists WHERE part_check_lists.session_id = $1",
    )
    .bind(part)
    .fetch_optional(pool)
    .await
    .map_err(col);
    let own = match own {
        // (a list of dicts, or one `dict(c)` raises on, was decided on: `specs_for` then logs it and takes no list)
        Ok(Some(Some(text))) => stored_json::loads_for_ports(text.as_bytes())
            .filter(|v| {
                v.as_array()
                    .is_some_and(|a| a.iter().all(|c| stored_json::dict(c).is_some()))
            })
            .unwrap_or_else(|| json!([])),
        Ok(_) => json!([]),
        Err(e) => {
            eprintln!("part checks not read - session={part} ({e})");
            json!([])
        }
    };
    let rows = build_check_rules_rs::port::check_rows(ported(&b), own)?;
    let stored = build_check_rules_rs::port::stored_checks(rows)?;
    // `L.set_checks` -> `aset_checks`: under the part's ledger lock, the row by its number (KeyError when gone)
    let mut tx = pool.begin().await.map_err(col)?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)")
        .bind(ledger::lock_key(part))
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    let row: Option<(uuid::Uuid, Value)> = sqlx::query_as(
        "SELECT part_builds.id, part_builds.checks FROM part_builds WHERE part_builds.session_id = $1 \
         AND part_builds.number = $2",
    )
    .bind(part)
    .bind(i32::try_from(number).map_err(|e| e.to_string())?)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some((id, old)) = row else {
        return Err(format!("KeyError: 'part {part} has no build #{number}'"));
    };
    if !same(&old, &stored) {
        sqlx::query("UPDATE part_builds SET checks = $2::jsonb, updated_at = now() WHERE part_builds.id = $1")
            .bind(id)
            .bind(stored_json::dumps(&stored_json::from_port(stored)))
            .execute(&mut *tx)
            .await
            .map_err(col)?;
    }
    tx.commit().await.map_err(col)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `[dict(c) for c in checks or []]` as CPython 3.12 answers each (printed by running it).
    #[test]
    fn a_check_list_reads_as_python_s_dict_calls() {
        let cases = [
            ("Raises", r#"[5]"#),
            ("Raises", r#""text""#),
            ("Raises", r#"[{"field": "cells"}, ["pairs"]]"#),
            ("Raises", r#"[null]"#),
            ("Raises", r#"[true]"#),
            ("Raises", r#"[1.5]"#),
            ("Raises", r#"["ab"]"#),
            ("Python", r#"[""]"#),
            ("Raises", r#"[{"f": 1}, "x"]"#),
            ("Python", r#"[[["field", "cells"], ["op", "<="]]]"#),
            ("Python", r#"[["fi", "op"]]"#),
            ("Raises", r#"[[[[1], 2]]]"#),
            ("Raises", r#"[[["a", 1, 2]]]"#),
            ("Python", r#"[{"a": 1, "b": 2}, [{"a": 1, "b": 2}]]"#),
            ("Raises", r#"{"a": 1}"#),
            ("Python", r#"{"": 1}"#),
            ("Raises", r#"5"#),
            ("Raises", r#"true"#),
            ("Raises", r#"1.5"#),
            ("Dicts", r#"{}"#),
            ("Dicts", r#""""#),
            ("Dicts", r#"0"#),
            ("Python", r#"[[]]"#),
            ("Dicts", r#"[{}]"#),
            ("Raises", r#"[[null]]"#),
            ("Python", r#"[["ab", "cd"]]"#),
            ("Dicts", r#"null"#),
            ("Dicts", r#"[]"#),
            ("Dicts", r#"[{"a": 1}, {"b": 2}]"#),
            ("Raises", r#"[[{"a": 1}]]"#),
            ("Python", r#"[[[null, 1]]]"#),
            ("Python", r#"[[[1.5, 2]]]"#),
            ("Raises", r#"[["ab"], 5]"#),
            ("Raises", r#"[[], 5]"#),
            ("Dicts", r#"[{"$int": "5"}]"#),
            ("Raises", r#"[1000000000000000000000000000000]"#),
        ];
        for (want, text) in cases {
            let v = stored_json::loads_for_ports(text.as_bytes()).unwrap_or_default();
            let got = match own_checks(&v) {
                Own::Dicts => "Dicts",
                Own::Raises => "Raises",
                Own::Python => "Python",
            };
            assert_eq!(got, want, "{text}");
        }
    }
}
