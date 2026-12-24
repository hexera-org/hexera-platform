//! The version card's Proceed, started here (application/card_press._start_version -> version_service.make): the
//! proposal read (`SqlStore.get_proposal`), refused or answered as made already, else the version made - the build read
//! through the ledger (`build_ledger.get_build`: its sync, as every ledger read), the part's live versions, the items the
//! build delivered that the proposal named (`available_items`: the job's artifact rows, the settings, the pictures),
//! the files copied byte for byte to `versions/{id}/files/`, `version.json` (and `settings.json`) written, the archive
//! packed as Python's `zipfile` packs it (the same headers, zlib's raw deflate at its default level, stored for what
//! is packed already) and uploaded, the version row inserted, the build's label set (`_label_build`), the proposal
//! marked made; then the line said in the conversation (`_say` -> `message.keep_change_request`), the card approved
//! (`CR.started`) and the answer.
//!
//! Python's: a payload of another shape than `propose` writes (a name, three ints, a note, a list of item refs, key
//! numbers), foreseen from the proposal alone before anything is counted and again under the session's row lock (the
//! build is never read there: a ledger sync that inserts a row would wait on that lock); and, read in `start` after the
//! claim (the press then hands back with nothing written but the ledger's own sync, the count given back): a build
//! with no job (a study's: its files are read from the study's outputs), file names a zip, a key or a temporary file
//! would change or refuse or that are not ASCII, two files of one name, and a bundle past `MOST_BYTES` (Python streams
//! it through files on disk; here it is held in memory).
//! Not compared byte for byte by any check: the archive's DOS times (each file's local time as written).

use std::collections::HashSet;
use std::io::Write as _;

use chrono::{Datelike, Timelike, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::super::projects::engine_tables::{FEA_EXPORTS, FLOW_ENGINES, FLOW_EXPORTS};
use super::super::super::projects::job_status::artifact_label;
use super::super::Session;
use super::Pressing;
use super::press_start::{self, Outcome};
use crate::{auth, stored_json};

type R<T> = Result<T, String>;

/// `version_service.make`'s refusals.
const NO_PROPOSAL: &str = "there is no such version proposal on this part";
const NOT_WAITING: &str = "that proposal is no longer waiting for Proceed";
/// The most bytes of files a version made here carries; a bigger bundle is Python's.
const MOST_BYTES: i64 = 32 * 1024 * 1024;
/// `_CARRIED`: the artifact classes a version may carry, with their item kind.
const CARRIED: [(&str, &str); 5] = [
    ("mesh_bundle", "bundle"),
    ("mesh", "mesh"),
    ("mesh_hints", "settings"),
    ("repair_report", "report"),
    ("signoff_report", "report"),
];
/// `available_items`' order of kinds.
const ORDER: [(&str, usize); 5] = [
    ("bundle", 0),
    ("mesh", 1),
    ("report", 2),
    ("settings", 3),
    ("log", 4),
];
/// `_copy_bundle`: suffixes stored in the archive as they are (packed already).
const PACKED: [&str; 7] = [".zip", ".gz", ".tgz", ".png", ".jpg", ".jpeg", ".webp"];
/// `version_service.FIELDS`' settings: the fact keys `is_setting` takes.
const SETTINGS: [&str; 4] = ["base_size_mm", "growth", "layers", "first_layer_mm"];

fn col(e: sqlx::Error) -> String {
    e.to_string()
}

// ------------------------------------------------------------------------------------------------------- the reads

/// A `version_proposals` row as `SqlStore._row` gives it.
struct Proposal {
    id: String,
    session_id: String,
    kind: String,
    status: String,
    study_id: Option<String>,
    payload: Value,
    version_id: Option<String>,
}

/// `SqlStore.get_proposal`.
async fn proposal(conn: &mut sqlx::PgConnection, id: &str) -> R<Option<Proposal>> {
    let row = sqlx::query(
        "SELECT id, session_id::text AS session_id, kind, status, study_id, payload, version_id \
         FROM version_proposals WHERE version_proposals.id = $1",
    )
    .bind(id)
    .fetch_optional(&mut *conn)
    .await
    .map_err(col)?;
    let Some(r) = row else { return Ok(None) };
    Ok(Some(Proposal {
        id: r.try_get("id").map_err(col)?,
        session_id: r.try_get("session_id").map_err(col)?,
        kind: r.try_get("kind").map_err(col)?,
        status: r.try_get("status").map_err(col)?,
        study_id: r.try_get("study_id").map_err(col)?,
        payload: r.try_get("payload").map_err(col)?,
        version_id: r.try_get("version_id").map_err(col)?,
    }))
}

/// The payload `propose` writes, as `make` takes it: None for any other shape (Python's).
struct Pay {
    name: String,
    major: i64,
    minor: i64,
    build: i64,
    note: String,
    items: Vec<String>,
    key_numbers: Value,
}

fn pay_of(v: &Value) -> Option<Pay> {
    let m = v.as_object()?;
    let int = |k: &str| {
        m.get(k)
            .and_then(Value::as_i64)
            .filter(|n| i32::try_from(*n).is_ok())
    };
    // `pay.get("note") or ""`, `pay.get("key_numbers") or {}`
    let note = match m.get("note") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(_) => return None,
    };
    let key_numbers = match m.get("key_numbers") {
        None | Some(Value::Null) => json!({}),
        Some(Value::Object(k)) => Value::Object(k.clone()),
        Some(other) if !vocabulary_rs::port::truthy(other) => json!({}),
        Some(_) => return None,
    };
    let items = m
        .get("items")?
        .as_array()?
        .iter()
        .map(|i| i.as_str().map(str::to_owned))
        .collect::<Option<Vec<_>>>()?;
    Some(Pay {
        name: m.get("name")?.as_str()?.to_owned(),
        major: int("major")?,
        minor: int("minor")?,
        build: int("build")?,
        note,
        items,
        key_numbers,
    })
}

/// `str(row.get("ref") or "")` of the card.
fn ref_of(row: &Value) -> R<String> {
    match row.get("ref") {
        Some(r) if vocabulary_rs::port::truthy(r) => turn_rs::port::py_str(r),
        _ => Ok(String::new()),
    }
}

/// One thing a version can carry (`Item`).
#[derive(Clone)]
struct Item {
    reference: String,
    kind: String,
    label: String,
    key: Option<String>,
    name: String,
}

/// `_export_file`.
fn export_file(logical_key: &str) -> Option<&'static str> {
    FEA_EXPORTS
        .iter()
        .chain(FLOW_EXPORTS)
        .find(|(k, _, _)| *k == logical_key)
        .map(|(_, file, _)| *file)
}

/// `_file_name`.
fn file_name(cls: &str, logical_key: &str, storage_key: &str) -> String {
    if let Some(named) = export_file(logical_key) {
        return named.to_owned();
    }
    let tail = storage_key.rsplit('/').next().unwrap_or_default();
    if !tail.is_empty() {
        return tail.to_owned();
    }
    if logical_key.is_empty() {
        cls.to_owned()
    } else {
        logical_key.to_owned()
    }
}

/// `_picture_key`: a picture's object key (the contract's Picture holds only `url` and `caption`).
fn picture_key(picture: &Value) -> Option<String> {
    for k in ["key", "object_key", "storage_key"] {
        if let Some(v) = picture.get(k).filter(|v| vocabulary_rs::port::truthy(v)) {
            return turn_rs::port::py_str(v).ok();
        }
    }
    let url = match picture.get("url") {
        Some(u) if vocabulary_rs::port::truthy(u) => turn_rs::port::py_str(u).ok()?,
        _ => String::new(),
    };
    (!url.is_empty() && !url.contains("://") && !url.starts_with('/') && !url.contains('?'))
        .then_some(url)
}

/// `_facts_of`: the build's facts without the ones that are None.
fn facts_of(build: &Value) -> Map<String, Value> {
    build
        .get("facts")
        .and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .filter(|(_, v)| !v.is_null())
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect()
        })
        .unwrap_or_default()
}

/// `_settings_of`.
fn settings_of(build: &Value) -> Map<String, Value> {
    facts_of(build)
        .into_iter()
        .filter(|(k, _)| SETTINGS.contains(&k.as_str()))
        .collect()
}

/// The build's pictures that have a key (`_picture_key`), as their keys.
fn picture_keys(build: &Value) -> Vec<String> {
    build
        .get("pictures")
        .and_then(Value::as_array)
        .map(|ps| ps.iter().filter_map(picture_key).collect())
        .unwrap_or_default()
}

/// `available_items` over the job's artifact rows (artifact type, logical key, storage key).
fn available_items(build: &Value, rows: &[(String, Option<String>, String)]) -> Vec<Item> {
    let engine = build
        .get("engine")
        .and_then(Value::as_str)
        .unwrap_or_default();
    let mut items: Vec<Item> = Vec::new();
    for (cls, logical, key) in rows {
        let logical = logical
            .clone()
            .filter(|l| !l.is_empty())
            .unwrap_or_else(|| cls.clone());
        let export = export_file(&logical);
        let carried = CARRIED.iter().find(|(c, _)| c == cls).map(|(_, k)| *k);
        if carried.is_none() && export.is_none() {
            continue;
        }
        if FLOW_ENGINES.contains(&engine) && logical == "mesh" && cls == "mesh" {
            continue; // a flow mesh's boundary .msh is the viewer's own file, not a download
        }
        let kind = if export.is_some() {
            "mesh"
        } else {
            carried.unwrap_or_default()
        };
        items.push(Item {
            reference: logical.clone(),
            kind: kind.to_owned(),
            label: artifact_label(cls, engine, &logical),
            key: Some(key.clone()),
            name: file_name(cls, &logical, key),
        });
    }
    let rank = |k: &str| ORDER.iter().find(|(o, _)| *o == k).map_or(9, |(_, n)| *n);
    items.sort_by_key(|i| rank(&i.kind));
    if !settings_of(build).is_empty() {
        items.push(Item {
            reference: "settings".into(),
            kind: "settings".into(),
            label: "Settings".into(),
            key: None,
            name: "settings.json".into(),
        });
    }
    let pics = picture_keys(build).len();
    if pics > 0 {
        items.push(Item {
            reference: "pictures".into(),
            kind: "pictures".into(),
            label: if pics > 1 {
                format!("{pics} pictures")
            } else {
                "1 picture".into()
            },
            key: None,
            name: String::new(),
        });
    }
    items
}

/// `SqlStore.build_artifacts(job_id)`: `ArtifactRepository.get_by_job` (the rows in the order the table gives them).
async fn artifacts(job: uuid::Uuid) -> R<Vec<(String, Option<String>, String)>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query(
        "SELECT artifacts.id, artifacts.job_id, artifacts.artifact_type::text AS artifact_type, \
         artifacts.logical_key, artifacts.storage_key, artifacts.size_bytes, artifacts.checksum, \
         artifacts.created_at FROM artifacts WHERE artifacts.job_id = $1",
    )
    .bind(job)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    rows.iter()
        .map(|r| {
            Ok((
                r.try_get("artifact_type").map_err(col)?,
                r.try_get("logical_key").map_err(col)?,
                r.try_get("storage_key").map_err(col)?,
            ))
        })
        .collect()
}

/// `SqlStore.list_versions(session_id)`: the live rows, oldest first, as `make` reads them (name, numbers, created_at
/// as `_iso` renders it, build number).
async fn live_versions(sid: uuid::Uuid) -> R<Vec<Value>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query(
        "SELECT id, name, major, minor, build_number, created_at FROM mesh_versions \
         WHERE mesh_versions.session_id = $1 AND mesh_versions.deleted_at IS NULL \
         ORDER BY mesh_versions.created_at, mesh_versions.id",
    )
    .bind(sid)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    rows.iter()
        .map(|r| {
            let at: chrono::DateTime<Utc> = r.try_get("created_at").map_err(col)?;
            Ok(json!({
                "id": r.try_get::<String, _>("id").map_err(col)?,
                "name": r.try_get::<String, _>("name").map_err(col)?,
                "major": r.try_get::<i32, _>("major").map_err(col)?,
                "minor": r.try_get::<i32, _>("minor").map_err(col)?,
                "build_number": r.try_get::<i32, _>("build_number").map_err(col)?,
                "created_at": at.format("%Y-%m-%dT%H:%M:%SZ").to_string(),
                "deleted_at": null,
            }))
        })
        .collect()
}

/// `str(r["name"]).strip().casefold()`.
fn name_key(name: &str) -> String {
    version_service_rs::port::casefold(version_service_rs::port::strip(name))
}

fn numbers(r: &Value) -> (i64, i64) {
    (
        r["major"].as_i64().unwrap_or_default(),
        r["minor"].as_i64().unwrap_or_default(),
    )
}

/// `_follows`: the newest live version of this name below this number.
fn follows(rows: &[Value], name: &str, major: i64, minor: i64) -> Option<Value> {
    let key = name_key(name);
    first_max(
        rows.iter()
            .filter(|r| name_key(r["name"].as_str().unwrap_or_default()) == key)
            .filter(|r| numbers(r) < (major, minor)),
        |r| {
            (
                numbers(r),
                r["created_at"].as_str().unwrap_or_default().to_owned(),
            )
        },
    )
    .cloned()
}

/// Python's `max(items, key=...)`: the first of the greatest (Rust's `max_by_key` keeps the last).
fn first_max<'a, K: Ord>(
    items: impl Iterator<Item = &'a Value>,
    key: impl Fn(&Value) -> K,
) -> Option<&'a Value> {
    let mut best: Option<(&Value, K)> = None;
    for item in items {
        let k = key(item);
        if best.as_ref().is_none_or(|(_, b)| k > *b) {
            best = Some((item, k));
        }
    }
    best.map(|(item, _)| item)
}

// ------------------------------------------------------------------------------------------------ what make does

/// What `make` came to, decided from reads (nothing written yet).
enum Plan {
    /// A VersionError: its words.
    Refused(String),
    /// The proposal was made already: the version's name and number.
    Made(String, String),
    /// The version to make.
    Make(Box<Making>),
    /// Python's.
    Handover,
    /// Read only as far as the proposal: made here unless what `start` reads of the build is Python's.
    Later,
}

/// The version `_write_version` makes, as read before it writes.
struct Making {
    proposal: String,
    study_id: Option<String>,
    pay: Pay,
    build: Value,
    rows: Vec<Value>,
    items: Vec<Item>,
}

/// `version_service.make` up to its first write, read only (the ledger read syncs it, as every ledger read does).
/// Not `full`: the proposal alone (`Later` where the build would be read next), so that nothing is synced before the
/// press is counted, nor under the session's row lock (a ledger row inserted then would wait on that lock).
async fn plan(
    sid: uuid::Uuid,
    sid_text: &str,
    row: &Value,
    conn: &mut sqlx::PgConnection,
    full: bool,
) -> R<Plan> {
    let reference = ref_of(row)?;
    let Some(p) = proposal(conn, &reference).await? else {
        return Ok(Plan::Refused(NO_PROPOSAL.into()));
    };
    if p.session_id != sid_text || p.kind != "version" {
        return Ok(Plan::Refused(NO_PROPOSAL.into()));
    }
    if p.status == "made"
        && let Some(vid) = p.version_id.as_deref().filter(|v| !v.is_empty())
    {
        let got = sqlx::query(
            "SELECT id, name, major, minor, build_number, follows_id, note, bundle, key_numbers, family, created_by, \
             created_at FROM mesh_versions WHERE mesh_versions.id = $1",
        )
        .bind(vid)
        .fetch_optional(&mut *conn)
        .await
        .map_err(col)?;
        if let Some(g) = got {
            let at: Option<chrono::DateTime<Utc>> = g.try_get("created_at").map_err(col)?;
            let mut row = Map::new();
            for k in ["id", "name", "follows_id", "note", "created_by"] {
                row.insert(
                    k.into(),
                    json!(g.try_get::<Option<String>, _>(k).map_err(col)?),
                );
            }
            for k in ["major", "minor", "build_number"] {
                row.insert(k.into(), json!(g.try_get::<i32, _>(k).map_err(col)?));
            }
            for k in ["bundle", "key_numbers", "family"] {
                row.insert(
                    k.into(),
                    g.try_get::<Option<Value>, _>(k)
                        .map_err(col)?
                        .unwrap_or_default(),
                );
            }
            row.insert(
                "created_at".into(),
                json!(at.map(|t| t.format("%Y-%m-%dT%H:%M:%SZ").to_string())),
            );
            // `_shaped(got)`: a row the contract's shape refuses fails the press in plain words, as in Python
            let shaped = version_service_rs::port::shape(Value::Object(row), false)?;
            return Ok(Plan::Made(
                shaped["name"].as_str().unwrap_or_default().to_owned(),
                shaped["number"].as_str().unwrap_or_default().to_owned(),
            ));
        }
    }
    if p.status != "proposed" {
        return Ok(Plan::Refused(NOT_WAITING.into()));
    }
    let Some(pay) = pay_of(&p.payload) else {
        return Ok(Plan::Handover);
    };
    if !full {
        return Ok(Plan::Later);
    }
    // `_build(session_id, build)`: the ledger read (its sync), the build of that number
    let Ok(builds) = super::super::super::build_ledger_record::builds(sid).await else {
        return Ok(Plan::Handover);
    };
    let Some(build) = builds
        .into_iter()
        .find(|b| b.get("number").and_then(Value::as_i64) == Some(pay.build))
    else {
        return Ok(Plan::Refused(format!(
            "build #{} is no longer on this part",
            pay.build
        )));
    };
    let rows = live_versions(sid).await?;
    // a family set's three members share one number; any other version's number is its own
    let key = name_key(&pay.name);
    if rows.iter().any(|r| {
        name_key(r["name"].as_str().unwrap_or_default()) == key
            && numbers(r) == (pay.major, pay.minor)
    }) {
        let next =
            version_service_rs::port::next_minor(Value::Array(rows.clone()), pay.name.clone())?;
        return Ok(Plan::Refused(format!(
            "{} v{}.{} already exists; the next free number is {next}",
            pay.name, pay.major, pay.minor
        )));
    }
    // (a study's build has no job: its files are the study's outputs, Python's)
    let job = build
        .get("job_id")
        .and_then(Value::as_str)
        .unwrap_or_default();
    if job.is_empty() {
        return Ok(Plan::Handover);
    }
    let Ok(job) = uuid::Uuid::parse_str(job) else {
        return Ok(Plan::Handover);
    };
    let wanted: HashSet<&str> = pay.items.iter().map(String::as_str).collect();
    let items: Vec<Item> = available_items(&build, &artifacts(job).await?)
        .into_iter()
        .filter(|i| wanted.contains(i.reference.as_str()))
        .collect();
    if items.is_empty() {
        return Ok(Plan::Refused(format!(
            "build #{} no longer has the files the proposal named",
            pay.build
        )));
    }
    // (a name the store's temporary files or the archive's own file could not hold is Python's: it fails there)
    let archive = format!("{} v{}.{}.zip", safe(&pay.name), pay.major, pay.minor);
    if archive.len() > 250 || !packs_here(&build, &items).await {
        return Ok(Plan::Handover);
    }
    Ok(Plan::Make(Box::new(Making {
        proposal: p.id,
        study_id: p.study_id,
        pay,
        build,
        rows,
        items,
    })))
}

/// Whether the archive is made here: every name in it plain ASCII that neither `zipfile` nor a key changes, no two
/// alike, and the files no bigger than `MOST_BYTES` together.
async fn packs_here(build: &Value, items: &[Item]) -> bool {
    let plain = |n: &str| {
        !n.is_empty()
            && n.is_ascii()
            && !matches!(n, "." | "..")
            && !n.contains(['/', '\\', '\0'])
            && n.bytes().all(|b| b >= b' ' && b != 0x7f)
            && n.len() <= 200
    };
    let mut names: Vec<String> = vec!["version.json".into()];
    let mut keys: Vec<String> = Vec::new();
    for item in items {
        match item.reference.as_str() {
            "settings" => names.push("settings.json".into()),
            "pictures" => {
                for (k, src) in picture_keys(build).iter().enumerate() {
                    let ext = suffix(src);
                    if !plain(&format!("p{ext}")) {
                        return false;
                    }
                    names.push(format!(
                        "pictures/{:02}{}",
                        k + 1,
                        if ext.is_empty() { ".png" } else { ext }
                    ));
                    keys.push(src.clone());
                }
            }
            _ => {
                if !plain(&item.name) {
                    return false;
                }
                names.push(item.name.clone());
                keys.push(item.key.clone().unwrap_or_default());
            }
        }
    }
    let unique: HashSet<&String> = names.iter().collect();
    if unique.len() != names.len() {
        return false;
    }
    let mut total = 0i64;
    for key in keys {
        match crate::storage::stat_object(&key).await {
            Ok(n) => total += n,
            Err(crate::storage::ReadError::NotFound) => {}
            Err(crate::storage::ReadError::Storage) => {
                // (a key the store refuses: Python's download fails the same; any other failure is unknown)
                if crate::storage::normalize_key(&key).is_ok() {
                    return false;
                }
            }
        }
    }
    total <= MOST_BYTES
}

/// `PurePath(name).suffix` (Python 3.12): from the last dot of the final component, none for a leading or trailing dot.
fn suffix(path: &str) -> &str {
    let name = path.rsplit('/').next().unwrap_or_default();
    match name.rfind('.') {
        Some(i) if i > 0 && i < name.len() - 1 => &name[i..],
        _ => "",
    }
}

// ---------------------------------------------------------------------------------------------- foreseen, reads only

/// Whether the press of this version card is answered here, read only.
pub(super) async fn foreseen(
    sid: &str,
    row: &Value,
    _session: &Session,
    conn: &mut sqlx::PgConnection,
) -> R<bool> {
    let id = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    Ok(!matches!(
        plan(id, sid, row, conn, false).await?,
        Plan::Handover
    ))
}

// ---------------------------------------------------------------------------------------------------------- the start

/// `card_press._start_version` on the claimed card, then `CR.started` and the answer.
pub(super) async fn start(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &auth::Principal,
    session: &Session,
    row: &Value,
) -> R<Outcome> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut conn = pool.acquire().await.map_err(col)?;
    let (name, number) = match plan(sid, sid_text, row, &mut conn, true).await? {
        Plan::Handover | Plan::Later => return Ok(Outcome::Handover),
        Plan::Refused(why) => {
            return Ok(Outcome::Refused(card_view_rs::port::not_saved(json!(why))?));
        }
        Plan::Made(name, number) => (name, number),
        Plan::Make(m) => {
            drop(conn);
            match make(sid, sid_text, &m).await {
                Ok(got) => got,
                // (a VersionError past the first write: a copy cut short)
                Err(e) if e.starts_with("VersionError: ") => {
                    let why = e.trim_start_matches("VersionError: ");
                    return Ok(Outcome::Refused(card_view_rs::port::not_saved(json!(why))?));
                }
                Err(e) => return Err(e),
            }
        }
    };
    let line = card_view_rs::port::saved_line(json!({"name": name, "number": number}))?;
    let line = line.as_str().unwrap_or_default().to_owned();
    say(sid, &p.owner_id, &line).await;
    let what = json!({"reply": line});
    let _ = session;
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

/// `_write_version`, then the proposal marked made: (the version's name, its number). Err where Python raises past
/// a VersionError (a file the store cannot give, a write that fails): what was written before stays, as in Python.
async fn make(sid: uuid::Uuid, sid_text: &str, m: &Making) -> R<(String, String)> {
    let pay = &m.pay;
    let vid = format!("v_{}", uuid::Uuid::new_v4().simple());
    let prev = follows(&m.rows, &pay.name, pay.major, pay.minor);
    let follows_id = prev.as_ref().map_or(Value::Null, |p| p["id"].clone());
    let number = format!("{}.{}", pay.major, pay.minor);
    let facts = Value::Object(facts_of(&m.build));
    let mut meta = Map::new();
    meta.insert("name".into(), json!(pay.name));
    meta.insert("number".into(), json!(number));
    meta.insert("build".into(), json!(pay.build));
    meta.insert("note".into(), json!(pay.note));
    meta.insert("key_numbers".into(), pay.key_numbers.clone());
    meta.insert("family".into(), Value::Null);
    meta.insert("follows".into(), follows_id.clone());
    let bundle = copy_bundle(&vid, &m.items, &m.build, &meta).await?;
    let created_by = creator_name(sid).await;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    sqlx::query(
        "INSERT INTO mesh_versions (id, session_id, name, major, minor, build_id, build_number, follows_id, note, \
         bundle_key, bundle, key_numbers, settings, facts, family, study_id, proposal_id, created_by, created_at, \
         deleted_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12::jsonb, $13::jsonb, $14::jsonb, \
         'null'::jsonb, $15, $16, $17, $18, NULL)",
    )
    .bind(&vid)
    .bind(sid)
    .bind(&pay.name)
    .bind(i32::try_from(pay.major).map_err(|e| e.to_string())?)
    .bind(i32::try_from(pay.minor).map_err(|e| e.to_string())?)
    .bind(m.build.get("id").and_then(Value::as_str))
    .bind(i32::try_from(pay.build).map_err(|e| e.to_string())?)
    .bind(follows_id.as_str())
    .bind(&pay.note)
    .bind(&bundle.0)
    .bind(stored_json::dumps(&bundle.1))
    .bind(stored_json::dumps(&pay.key_numbers))
    .bind(stored_json::dumps(&Value::Object(settings_of(&m.build))))
    .bind(stored_json::dumps(&facts))
    .bind(m.study_id.as_deref())
    .bind(&m.proposal)
    .bind(&created_by)
    .bind(Utc::now())
    .execute(pool)
    .await
    .map_err(col)?;
    label_build(sid, sid_text, pay.build).await?;
    sqlx::query(
        "UPDATE version_proposals SET status = 'made', version_id = $2, updated_at = $3 \
         WHERE version_proposals.id = $1",
    )
    .bind(&m.proposal)
    .bind(&vid)
    .bind(Utc::now())
    .execute(pool)
    .await
    .map_err(col)?;
    Ok((pay.name.clone(), number))
}

/// `SqlStore.creator_name`: the name of the person whose part this is ("" when the account has none, or it cannot
/// be read).
async fn creator_name(sid: uuid::Uuid) -> String {
    let read = async {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let owner: Option<Option<String>> = sqlx::query_scalar(
            "SELECT chat_sessions.owner_id FROM chat_sessions WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
        let Some(owner) = owner.flatten().filter(|o| !o.is_empty()) else {
            return Ok::<_, String>(String::new());
        };
        let id = match crate::validation::stdlib_uuid(&owner) {
            Some(Some(id)) => Some(id),
            _ => None,
        };
        let user = sqlx::query(
            "SELECT users.name, users.email FROM users WHERE users.firebase_uid = $1 OR users.id = $2 LIMIT 1",
        )
        .bind(&owner)
        .bind(id)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
        let Some(user) = user else {
            return Ok(String::new());
        };
        let name: Option<String> = user.try_get("name").map_err(col)?;
        let email: Option<String> = user.try_get("email").map_err(col)?;
        let name = py_compat::strip(name.as_deref().unwrap_or_default()).to_owned();
        Ok(if name.is_empty() {
            email
                .unwrap_or_default()
                .split('@')
                .next()
                .unwrap_or_default()
                .to_owned()
        } else {
            name
        })
    };
    read.await.unwrap_or_else(|e: String| {
        eprintln!("versions: the maker's name was not read - session={sid}: {e}");
        String::new()
    })
}

/// `_label_build`: the build's version label is its newest live version's "Name v1.2" (none when every one is
/// deleted), set through the ledger (`DbLedger.aset_version`, whose failure is logged). Err only where the versions
/// cannot be read (as in Python, outside its `try`).
async fn label_build(sid: uuid::Uuid, sid_text: &str, build: i64) -> R<()> {
    let rows: Vec<Value> = live_versions(sid)
        .await?
        .into_iter()
        .filter(|r| r["build_number"].as_i64() == Some(build))
        .collect();
    let set = async {
        let newest = first_max(rows.iter(), |r| {
            (
                r["created_at"].as_str().unwrap_or_default().to_owned(),
                numbers(r),
            )
        });
        let label: Option<String> = newest.map(|n| {
            let (major, minor) = numbers(n);
            format!(
                "{} v{major}.{minor}",
                n["name"].as_str().unwrap_or_default()
            )
            .chars()
            .take(128)
            .collect()
        });
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let mut tx = pool.begin().await.map_err(col)?;
        sqlx::query("SELECT pg_advisory_xact_lock($1)")
            .bind(super::super::super::build_ledger_record::lock_key(sid))
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        let found = sqlx::query(
            "SELECT part_builds.id, part_builds.version FROM part_builds \
             WHERE part_builds.session_id = $1 AND part_builds.number = $2",
        )
        .bind(sid)
        .bind(i32::try_from(build).map_err(|e| e.to_string())?)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        let Some(found) = found else {
            return Err(format!("KeyError: 'part {sid_text} has no build #{build}'"));
        };
        let current: Option<String> = found.try_get("version").map_err(col)?;
        if current != label {
            let id: uuid::Uuid = found.try_get("id").map_err(col)?;
            sqlx::query(
                "UPDATE part_builds SET version = $2, updated_at = now() WHERE part_builds.id = $1",
            )
            .bind(id)
            .bind(&label)
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        }
        tx.commit().await.map_err(col)
    };
    if let Err(e) = set.await {
        eprintln!("versions: build #{build}'s version label was not set ({e})");
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------------ the bundle

/// `_copy_bundle`: each chosen file copied byte for byte to `versions/{vid}/files/`, the settings and a version.json
/// written, all packed into `versions/{vid}/<name> v<number>.zip`: (the archive's key, its record {files, bytes,
/// objects}).
async fn copy_bundle(
    vid: &str,
    items: &[Item],
    build: &Value,
    meta: &Map<String, Value>,
) -> R<(String, Value)> {
    let prefix = format!("versions/{vid}/");
    let mut copied: Vec<Value> = Vec::new();
    let mut files: Vec<String> = Vec::new();
    let mut packed: Vec<Packed> = Vec::new();
    for item in items {
        if item.reference == "settings" {
            let mut doc = Map::new();
            doc.insert("build".into(), meta["build"].clone());
            doc.insert("settings".into(), Value::Object(settings_of(build)));
            doc.insert("facts".into(), Value::Object(facts_of(build)));
            let text = indented(&Value::Object(doc), true);
            packed.push(Packed::now("settings.json".into(), text.into_bytes()));
            files.push(item.label.clone());
            continue;
        }
        if item.reference == "pictures" {
            let mut n = 0;
            for (k, src) in picture_keys(build).iter().enumerate() {
                let ext = match suffix(src) {
                    "" => ".png",
                    e => e,
                };
                let arc = format!("pictures/{:02}{ext}", k + 1);
                let bytes = match crate::storage::get_bytes(src).await {
                    Ok(b) => b,
                    Err(e) => {
                        // one picture never stops a version
                        eprintln!("versions: picture {src} was not copied ({e})");
                        continue;
                    }
                };
                copied.push(upload(&bytes, &format!("{prefix}files/{arc}"), src).await?);
                packed.push(Packed::now(arc, bytes));
                n += 1;
            }
            if n > 0 {
                files.push(if n > 1 {
                    format!("{n} pictures")
                } else {
                    "1 picture".into()
                });
            }
            continue;
        }
        let arc = item.name.clone();
        let key = item.key.clone().unwrap_or_default();
        let bytes = crate::storage::get_bytes(&key)
            .await
            .map_err(|e| format!("StorageError: minio download failed for {key}: {e}"))?;
        copied.push(upload(&bytes, &format!("{prefix}files/{arc}"), &key).await?);
        packed.push(Packed::now(arc, bytes));
        files.push(item.label.clone());
    }
    let mut manifest = meta.clone();
    manifest.insert("version".into(), json!(vid));
    manifest.insert(
        "files".into(),
        Value::Array(
            copied
                .iter()
                .map(|c| json!({"name": c["name"], "bytes": c["bytes"], "from": c["from"]}))
                .collect(),
        ),
    );
    let manifest = Packed::now(
        "version.json".into(),
        indented(&Value::Object(manifest), false).into_bytes(),
    );
    let name = meta["name"].as_str().unwrap_or_default();
    let number = meta["number"].as_str().unwrap_or_default();
    let archive = zipped(std::iter::once(&manifest).chain(&packed), file_mode())?;
    let key = format!("{prefix}{} v{number}.zip", safe(name));
    let size = archive.len();
    crate::storage::put_bytes(&key, archive, "application/zip")
        .await
        .map_err(|e| format!("StorageError: {e}"))?;
    Ok((
        key,
        json!({"files": files, "bytes": size, "objects": copied}),
    ))
}

/// `_upload`: one copied file uploaded (no content type: the store's `application/octet-stream`), its size checked
/// against the source's.
async fn upload(bytes: &[u8], key: &str, source: &str) -> R<Value> {
    crate::storage::put_bytes(key, bytes.to_vec(), "application/octet-stream")
        .await
        .map_err(|e| format!("StorageError: {e}"))?;
    let size = bytes.len();
    if let Ok(n) = crate::storage::stat_object(source).await
        && usize::try_from(n).ok() != Some(size)
    {
        return Err(format!(
            "VersionError: a file did not copy whole ({size} of {n} bytes); nothing was saved"
        ));
    }
    let name = key.rsplit_once("/files/").map_or(key, |(_, n)| n);
    Ok(json!({"name": name, "key": key, "bytes": size, "from": source}))
}

/// `_safe`: `re.sub(r"[^A-Za-z0-9._ -]+", "_", text).strip(" .") or "version"`.
fn safe(text: &str) -> String {
    let mut out = String::new();
    let mut run = false;
    for c in text.chars() {
        if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ' ' | '-') {
            out.push(c);
            run = false;
        } else if !run {
            out.push('_');
            run = true;
        }
    }
    let kept = out.trim_matches([' ', '.']);
    if kept.is_empty() {
        "version".into()
    } else {
        kept.to_owned()
    }
}

/// `json.dumps(v, indent=2[, sort_keys=True])`: two spaces a level, `": "` after a key, `","` at a line's end, every
/// character past ASCII escaped.
fn indented(v: &Value, sort_keys: bool) -> String {
    fn write(v: &Value, level: usize, sort_keys: bool, out: &mut String) {
        let pad = |n: usize| "  ".repeat(n);
        match v {
            Value::Array(a) if !a.is_empty() => {
                out.push('[');
                for (i, x) in a.iter().enumerate() {
                    out.push_str(if i > 0 { ",\n" } else { "\n" });
                    out.push_str(&pad(level + 1));
                    write(x, level + 1, sort_keys, out);
                }
                out.push('\n');
                out.push_str(&pad(level));
                out.push(']');
            }
            Value::Object(m) if !m.is_empty() => {
                let mut entries: Vec<(&String, &Value)> = m.iter().collect();
                if sort_keys {
                    entries.sort_by(|a, b| a.0.cmp(b.0));
                }
                out.push('{');
                for (i, (k, x)) in entries.into_iter().enumerate() {
                    out.push_str(if i > 0 { ",\n" } else { "\n" });
                    out.push_str(&pad(level + 1));
                    out.push_str(&stored_json::dumps(&json!(k)));
                    out.push_str(": ");
                    write(x, level + 1, sort_keys, out);
                }
                out.push('\n');
                out.push_str(&pad(level));
                out.push('}');
            }
            other => out.push_str(&stored_json::dumps(other)),
        }
    }
    let mut out = String::new();
    write(v, 0, sort_keys, &mut out);
    out
}

// --------------------------------------------------------------------------------------------------- the archive

/// One file of the archive: its name, its bytes and the local time it was written (`ZipInfo.from_file`'s mtime).
struct Packed {
    arc: String,
    bytes: Vec<u8>,
    at: chrono::DateTime<chrono::Local>,
}

impl Packed {
    fn now(arc: String, bytes: Vec<u8>) -> Self {
        Self {
            arc,
            bytes,
            at: chrono::Local::now(),
        }
    }
}

/// The regular-file mode a file gets here (`0o666` less the process's umask), as `ZipInfo.from_file` reads it from
/// `st_mode`.
fn file_mode() -> u32 {
    let umask = std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| {
            s.lines()
                .find_map(|l| l.strip_prefix("Umask:"))
                .and_then(|m| u32::from_str_radix(m.trim(), 8).ok())
        })
        .unwrap_or(0o022);
    0o100_000 | (0o666 & !umask)
}

/// `zipfile.ZipFile(archive, "w", allowZip64=True)` with each file written by `z.write(path, arc, compress_type=...)`
/// to a seekable file: a local header rewritten with the CRC and sizes once the data is written (no data descriptor),
/// version 2.0 made on Unix, zlib's raw deflate at its default level (`zipfile`'s compressor) for all but what is
/// packed already (stored), then the central directory and the end record, no comments, no extra fields.
fn zipped<'a>(entries: impl Iterator<Item = &'a Packed>, mode: u32) -> R<Vec<u8>> {
    let mut out: Vec<u8> = Vec::new();
    let mut central: Vec<u8> = Vec::new();
    let mut count: u16 = 0;
    let u32_of = |n: usize| u32::try_from(n).map_err(|e| e.to_string());
    for e in entries {
        let stored = PACKED.contains(&suffix(&e.arc).to_ascii_lowercase().as_str());
        let method: u16 = if stored { 0 } else { 8 };
        let data = if stored {
            e.bytes.clone()
        } else {
            let mut z = flate2::write::DeflateEncoder::new(Vec::new(), flate2::Compression::new(6));
            z.write_all(&e.bytes).map_err(|x| x.to_string())?;
            z.finish().map_err(|x| x.to_string())?
        };
        let mut crc = flate2::Crc::new();
        crc.update(&e.bytes);
        let crc = crc.sum();
        let t = &e.at;
        let year = u16::try_from(t.year() - 1980).map_err(|x| x.to_string())?;
        let date: u16 = year << 9 | (t.month() as u16) << 5 | t.day() as u16;
        let time: u16 =
            (t.hour() as u16) << 11 | (t.minute() as u16) << 5 | (t.second() as u16 / 2);
        let offset = u32_of(out.len())?;
        let name = e.arc.as_bytes();
        let name_len = u16::try_from(name.len()).map_err(|x| x.to_string())?;
        let (csize, size) = (u32_of(data.len())?, u32_of(e.bytes.len())?);
        out.extend_from_slice(b"PK\x03\x04");
        out.extend_from_slice(&[20, 0]);
        for v in [0u16, method, time, date] {
            out.extend_from_slice(&v.to_le_bytes());
        }
        for v in [crc, csize, size] {
            out.extend_from_slice(&v.to_le_bytes());
        }
        for v in [name_len, 0] {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out.extend_from_slice(name);
        out.extend_from_slice(&data);
        central.extend_from_slice(b"PK\x01\x02");
        central.extend_from_slice(&[20, 3, 20, 0]);
        for v in [0u16, method, time, date] {
            central.extend_from_slice(&v.to_le_bytes());
        }
        for v in [crc, csize, size] {
            central.extend_from_slice(&v.to_le_bytes());
        }
        for v in [name_len, 0, 0, 0, 0] {
            central.extend_from_slice(&v.to_le_bytes());
        }
        for v in [mode << 16, offset] {
            central.extend_from_slice(&v.to_le_bytes());
        }
        central.extend_from_slice(name);
        count += 1;
    }
    let start = u32_of(out.len())?;
    let size = u32_of(central.len())?;
    out.extend_from_slice(&central);
    out.extend_from_slice(b"PK\x05\x06");
    for v in [0u16, 0, count, count] {
        out.extend_from_slice(&v.to_le_bytes());
    }
    for v in [size, start] {
        out.extend_from_slice(&v.to_le_bytes());
    }
    out.extend_from_slice(&0u16.to_le_bytes());
    Ok(out)
}

// ----------------------------------------------------------------------------------------------------- the chat

/// `card_press._say` -> `message.keep_change_request(said="", reply=line)`: under the session's row lock, the line
/// appended as the assistant's turn (no tool's name), when the session is still the owner's. Never fails (logged).
pub(super) async fn say(sid: uuid::Uuid, owner: &str, line: &str) {
    let kept = async {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let mut tx = pool.begin().await.map_err(col)?;
        let locked = sqlx::query(
            "SELECT owner_id, messages::text AS messages FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
        )
        .bind(sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        let Some(r) = locked else {
            return Ok::<_, String>(());
        };
        if r.try_get::<String, _>("owner_id").map_err(col)? != owner {
            return Ok(());
        }
        let raw: Option<String> = r.try_get("messages").map_err(col)?;
        let messages = match raw {
            None => Value::Null,
            Some(raw) => {
                stored_json::loads_for_ports(raw.as_bytes()).ok_or("messages: not JSON")?
            }
        };
        // `list(s.messages or [])`
        // (`(locked.messages or [])[-2:]`: any falsy value, an empty dict included, is no message)
        let mut all: Vec<Value> = match messages {
            v if !vocabulary_rs::port::truthy(&v) => Vec::new(),
            Value::Array(a) => a,
            // (`messages[-2:]` of a dict raises before anything is written)
            Value::Object(_) => return Err("TypeError: unhashable type: 'slice'".into()),
            Value::String(s) => s.chars().map(|c| json!(c.to_string())).collect(),
            _ => return Err("TypeError: the messages are not iterable".into()),
        };
        let said = engine_text_rs::port::without_tool_names(line.to_owned())?;
        all.push(json!({"role": "assistant", "content": said}));
        sqlx::query("UPDATE chat_sessions SET messages = $2::jsonb, updated_at = now() WHERE chat_sessions.id = $1")
            .bind(sid)
            .bind(stored_json::dumps(&Value::Array(all)))
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        tx.commit().await.map_err(col)
    };
    if let Err(e) = kept.await {
        eprintln!("card press: the press was not kept in the chat - session={sid}: {e}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_as_python_reads_them() {
        assert_eq!(suffix("a/b/mesh.tar.gz"), ".gz");
        assert_eq!(suffix("a/.gz"), "");
        assert_eq!(suffix("a/b."), "");
        assert_eq!(suffix("noext"), "");
        assert_eq!(safe("Wing  mesh/2 ✓"), "Wing  mesh_2 _");
        assert_eq!(safe(" ..✓.. "), "_");
        assert_eq!(safe(" .. "), "version");
        assert_eq!(file_name("mesh", "mesh", "jobs/x/mesh.msh"), "mesh.msh");
        assert_eq!(file_name("mesh", "", "jobs/x/"), "mesh");
    }

    #[test]
    fn indented_as_json_dumps_writes_it() {
        let v = json!({"b": [1, 2.5, {"z": null, "a": "é"}], "a": {}, "c": []});
        assert_eq!(
            indented(&v, true),
            "{\n  \"a\": {},\n  \"b\": [\n    1,\n    2.5,\n    {\n      \"a\": \"\\u00e9\",\n      \"z\": null\n    }\n  ],\n  \"c\": []\n}"
        );
    }

    /// `zipfile.ZipFile(.., "w", allowZip64=True)` with each member written at 2026-12-23 07:41:37, mode 0o100664
    /// (Python 3.12, zlib 1.3.2), base64.
    const ZIPPED: &str = "UEsDBBQAAAAIADI9l12gltCPIwAAACcAAAAMAAAAdmVyc2lvbi5qc29uq+ZSUFDKS8xNVbJSUArPzEtX0gGLlOYmpRaBxAz1DJS4agFQSwMEFAAAAAgAMj2XXZNGDWcSAAAAEAAAAA0AAABzZXR0aW5ncy5qc29uq+ZSUFBKKs3MSVGyUjDmqgUAUEsDBBQAAAAAADI9l10q38CwAAMAAAADAAAPAAAAcGljdHVyZXMvMDEucG5nAAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8gISIjJCUmJygpKissLS4vMDEyMzQ1Njc4OTo7PD0+P0BBQkNERUZHSElKS0xNTk9QUVJTVFVWV1hZWltcXV5fYGFiY2RlZmdoaWprbG1ub3BxcnN0dXZ3eHl6e3x9fn+AgYKDhIWGh4iJiouMjY6PkJGSk5SVlpeYmZqbnJ2en6ChoqOkpaanqKmqq6ytrq+wsbKztLW2t7i5uru8vb6/wMHCw8TFxsfIycrLzM3Oz9DR0tPU1dbX2Nna29zd3t/g4eLj5OXm5+jp6uvs7e7v8PHy8/T19vf4+fr7/P3+/wABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4fICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj9AQUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVpbXF1eX2BhYmNkZWZnaGlqa2xtbm9wcXJzdHV2d3h5ent8fX5/gIGCg4SFhoeIiYqLjI2Oj5CRkpOUlZaXmJmam5ydnp+goaKjpKWmp6ipqqusra6vsLGys7S1tre4ubq7vL2+v8DBwsPExcbHyMnKy8zNzs/Q0dLT1NXW19jZ2tvc3d7f4OHi4+Tl5ufo6err7O3u7/Dx8vP09fb3+Pn6+/z9/v8AAQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyAhIiMkJSYnKCkqKywtLi8wMTIzNDU2Nzg5Ojs8PT4/QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl9gYWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXp7fH1+f4CBgoOEhYaHiImKi4yNjo+QkZKTlJWWl5iZmpucnZ6foKGio6SlpqeoqaqrrK2ur7CxsrO0tba3uLm6u7y9vr/AwcLDxMXGx8jJysvMzc7P0NHS09TV1tfY2drb3N3e3+Dh4uPk5ebn6Onq6+zt7u/w8fLz9PX29/j5+vv8/f7/UEsDBBQAAAAIADI9l13XArlUSAAAABAnAAAIAAAAbWVzaC5tc2jtyLEJgDAQAMA+U3yROiikyATpMoSFkEYE4/44h3BXXh7nmv1+ruONWvbYoqXsnHPOOeecc84555xzzjnnnHPOOeecc8797D5QSwMEFAAAAAgAMj2XXQAAAAACAAAAAAAAAAoAAABlbXB0eS5qc29uAwBQSwECFAMUAAAACAAyPZddoJbQjyMAAAAnAAAADAAAAAAAAAAAAAAAtIEAAAAAdmVyc2lvbi5qc29uUEsBAhQDFAAAAAgAMj2XXZNGDWcSAAAAEAAAAA0AAAAAAAAAAAAAALSBTQAAAHNldHRpbmdzLmpzb25QSwECFAMUAAAAAAAyPZddKt/AsAADAAAAAwAADwAAAAAAAAAAAAAAtIGKAAAAcGljdHVyZXMvMDEucG5nUEsBAhQDFAAAAAgAMj2XXdcCuVRIAAAAECcAAAgAAAAAAAAAAAAAALSBtwMAAG1lc2gubXNoUEsBAhQDFAAAAAgAMj2XXQAAAAACAAAAAAAAAAoAAAAAAAAAAAAAALSBJQQAAGVtcHR5Lmpzb25QSwUGAAAAAAUABQAgAQAATwQAAAAA";

    #[test]
    fn zipped_as_zipfile_writes_it() {
        use base64::Engine as _;
        use chrono::TimeZone as _;
        let at = chrono::Local
            .with_ymd_and_hms(2026, 12, 23, 7, 41, 37)
            .single()
            .expect("a local time");
        let mut pic = Vec::new();
        for _ in 0..3 {
            pic.extend(0u8..=255);
        }
        let files: Vec<Packed> = [
            (
                "version.json",
                b"{\n  \"name\": \"Wing\",\n  \"number\": \"1.0\"\n}".to_vec(),
            ),
            ("settings.json", b"{\n  \"build\": 3\n}".to_vec()),
            ("pictures/01.png", pic),
            ("mesh.msh", b"$MeshFormat 4.1 0 8\n".repeat(500)),
            ("empty.json", Vec::new()),
        ]
        .into_iter()
        .map(|(arc, bytes)| Packed {
            arc: arc.into(),
            bytes,
            at,
        })
        .collect();
        let want = base64::engine::general_purpose::STANDARD
            .decode(ZIPPED)
            .expect("base64");
        assert_eq!(zipped(files.iter(), 0o100_664).expect("zipped"), want);
    }
}
