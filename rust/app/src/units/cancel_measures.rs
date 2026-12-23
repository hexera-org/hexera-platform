//! `checks_compare.measure_build`'s measures for a job with a viewer payload (the cancel's `job_end` hook, before the
//! build's check list is written): the build facts its summary gives (`surface_extras.summary_facts`, ported in
//! payload-facts-rs) merged into the build's ledger row (`build_ledger.aadd_facts`), its light grid made and kept beside
//! it (`grid_payload.stored_grid`: under `GRID_MAX_FACES` the view as it is), and its spreads counted and kept
//! (`plot_spreads.of_job`, `spreads_of` ported in spread-records-rs). The first step that raises ends the measures; the
//! caller logs it and writes the checks.
//!
//! `decide` says whether Rust does these exactly with what is stored now: a payload it reads as `json.loads` does (or
//! knows `json.loads` refuses); no fact the ledger's rows would give back rounded (they are read as serde reads JSON);
//! a kept grid and kept spreads it reads as Python does; and no grid to thin (a view past the cap with no grid kept is
//! Python's: the thinning runs in Python's process, where the geometry service could fail or time out).

use serde_json::{Map, Value, json};

use crate::stored_json;
use crate::validation::py_json;

/// `application/viewer_payload.VIEWER_LOGICAL_KEY`.
const VIEWER: &str = "viewer_data";
/// `grid_payload.GRID_NAME` and `GRID_MAX_FACES`.
const GRID_NAME: &str = "viewer_grid.json";
const GRID_MAX_FACES: i64 = 300_000;
/// `plot_spreads.NAME` and `spread_records.VERSION`.
const SPREADS_NAME: &str = "viewer_spreads.json";
const SPREADS_VERSION: i64 = 1;
/// Said when what is stored changed since the cancel was decided into what Rust does not do as Python does (a race:
/// the run's worker writing as it was cancelled).
const CHANGED: &str = "what the view keeps changed since the cancel was decided and is Python's to read; not measured here";

/// A dict as the ports hand one over (one of the document's own that reads like a marker arrives wrapped).
fn own_dict(v: &Value) -> Option<&Map<String, Value>> {
    let m = v.as_object()?;
    if m.len() == 1
        && let Some(Value::Object(inner)) = m.get("$object")
    {
        return Some(inner);
    }
    stored_json::dict(v)
}

/// What a stored document reads as: `Some(Some(v))` its value, `Some(None)` where `json.loads` raises on it, `None`
/// for a document not modelled here (another encoding, a lone surrogate in a key, nesting past the model's depth).
fn read_doc(raw: &[u8]) -> Option<Option<Value>> {
    if let Some(v) = stored_json::loads_for_ports(raw) {
        return Some(Some(v));
    }
    match py_json::loads(raw) {
        py_json::Loaded::Invalid { .. } => Some(None),
        _ => None,
    }
}

/// The job's stored viewer payload as `grid_payload.viewer_payload` reads it.
pub(super) enum Viewer {
    /// No payload row, or a payload that is no dict: no surface.
    Without,
    /// The payload's `surface` (`(data or {}).get("surface")`, Null when absent).
    Surface(Value),
    /// Where Python raises (the words logged).
    Raises(String),
}

/// `grid_payload.viewer_payload(job_id)`: the artifact row by its logical key (`scalar_one_or_none`), its object, the
/// JSON. Ok(None) for a document not modelled here; Err where the store or the database cannot be read.
async fn viewer(pool: &sqlx::PgPool, job_id: uuid::Uuid) -> Result<Option<Viewer>, String> {
    let keys: Vec<String> = sqlx::query_scalar(
        "SELECT artifacts.storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = $2",
    )
    .bind(job_id)
    .bind(VIEWER)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    // (UNIQUE(job_id, logical_key): one row at most)
    let key = match keys.as_slice() {
        [] => return Ok(Some(Viewer::Without)),
        [key] => key,
        _ => {
            return Ok(Some(Viewer::Raises(
                "MultipleResultsFound: Multiple rows were found when one or none was required"
                    .into(),
            )));
        }
    };
    let raw = crate::storage::get_bytes(key).await?;
    Ok(read_doc(&raw).map(|got| match got {
        None => Viewer::Raises("JSONDecodeError: the stored viewer payload is not JSON".into()),
        Some(data) => match own_dict(&data) {
            Some(d) => Viewer::Surface(d.get("surface").cloned().unwrap_or(Value::Null)),
            None => Viewer::Without,
        },
    }))
}

/// `grid_of(for_workspace(surface))` under the cap: the view as it is, saying so. None where it is the thinning's (past
/// the cap, or a count past 64 bits): the geometry service's. Err where Python raises.
fn light_grid(surface: &Value) -> Result<Option<Value>, String> {
    let served = view_shape_rs::port::for_workspace(surface.clone())?;
    let mut out = own_dict(&served)
        .cloned()
        .ok_or_else(|| "TypeError: the workspace view is not a dict".to_owned())?;
    // `[p for p in surf.get("patches") or () if isinstance(p, Mapping)]`
    let patches = out
        .get("patches")
        .filter(|p| py_compat::truthy(p))
        .map_or(Ok(Vec::new()), py_compat::iterate)?;
    let mut total: i64 = 0;
    for p in patches {
        if own_dict(&p).is_none() {
            continue;
        }
        let n = payload_facts_rs::port::_drawn_count(p)?;
        let Some(n) = n.as_i64().and_then(|n| total.checked_add(n)) else {
            return Ok(None);
        };
        total = n;
    }
    if total > GRID_MAX_FACES {
        return Ok(None);
    }
    out.insert("grid".into(), json!({"thinned": false, "faces": total}));
    Ok(Some(Value::Object(out)))
}

/// What is kept beside the view already, as Python reads it.
#[derive(PartialEq, Eq)]
enum Kept {
    /// None, or one Python reads and makes again.
    No,
    /// One Python takes as it is.
    Yes,
    /// One Python takes and then raises on (`stored_grid_at`'s `json.loads(held.raw)`).
    Raises,
    /// One the model here does not read as Python does.
    Unknown,
}

/// `grid_held_at`'s look at the kept grid (`Held(raw)`: a dict whose `patches` is not None), then `stored_grid_at`'s
/// `json.loads(held.raw)` of it, outside `grid_held_at`'s `try`.
async fn grid_kept(key: &str) -> Kept {
    let raw = async {
        if !crate::storage::exists(key).await? {
            return Ok(None);
        }
        crate::storage::get_bytes(key).await.map(Some)
    };
    let raw = match raw.await {
        Ok(Some(raw)) => raw,
        Ok(None) => return Kept::No,
        Err(e) => {
            eprintln!("grid payload cache unreadable for {key}: {e}");
            return Kept::No;
        }
    };
    let held = match stored_json::Held::new(raw.clone()) {
        Ok(held) => held,
        Err(_) if read_doc(&raw).is_none() => return Kept::Unknown,
        Err(e) => {
            eprintln!("grid payload cache unreadable for {key}: {e}");
            return Kept::No;
        }
    };
    if stored_json::dict(&held.data).is_none()
        || held.data.get("patches").is_none_or(Value::is_null)
    {
        return Kept::No;
    }
    match read_doc(&raw) {
        Some(Some(_)) => Kept::Yes,
        Some(None) => Kept::Raises,
        None => Kept::Unknown,
    }
}

/// `plot_spreads.stored`'s look at the kept counts: this version's, with its three keys (a missing one raises
/// KeyError there and the counts are made again).
async fn spreads_kept(key: &str) -> Kept {
    let raw = async {
        if !crate::storage::exists(key).await? {
            return Ok(None);
        }
        crate::storage::get_bytes(key).await.map(Some)
    };
    let raw = match raw.await {
        Ok(Some(raw)) => raw,
        Ok(None) => return Kept::No,
        Err(e) => {
            eprintln!("kept spreads unreadable at {key} ({e})");
            return Kept::No;
        }
    };
    let got = match read_doc(&raw) {
        None => return Kept::Unknown,
        Some(None) => {
            eprintln!("kept spreads unreadable at {key} (JSONDecodeError)");
            return Kept::No;
        }
        Some(Some(got)) => got,
    };
    let ok = own_dict(&got).is_some_and(|m| {
        m.get("v")
            .is_some_and(|v| crate::units::version_service::py_eq(v, &json!(SPREADS_VERSION)))
            && ["default", "measures", "note"]
                .iter()
                .all(|k| m.contains_key(*k))
    });
    if ok { Kept::Yes } else { Kept::No }
}

/// A fact the ledger's rows would not give back as stored: an int past 64 bits, or a float jsonb writes back as such
/// an int (2**63 and past), read here as serde reads JSON, which rounds it.
fn rounded_back(v: &Value) -> bool {
    v.get("$int").is_some()
        || v.as_f64()
            .is_some_and(|x| v.is_f64() && x.abs() >= 2f64.powi(63))
}

/// Whether Rust does the measures of this job exactly (see the module's head). Err where a read failed.
pub(super) async fn decide(pool: &sqlx::PgPool, job_id: uuid::Uuid) -> Result<bool, String> {
    let surface = match viewer(pool, job_id).await? {
        None => return Ok(false),
        Some(Viewer::Surface(s)) if py_compat::truthy(&s) => s,
        Some(_) => return Ok(true),
    };
    if let Ok(facts) = payload_facts_rs::port::summary_facts(Some(surface.clone()))
        && own_dict(&facts).is_some_and(|f| f.values().any(rounded_back))
    {
        return Ok(false);
    }
    let job = job_id.hyphenated().to_string();
    match grid_kept(&format!("jobs/{job}/{GRID_NAME}")).await {
        Kept::Yes | Kept::Raises => {}
        Kept::Unknown => return Ok(false),
        // a grid Python would thin (past the cap) is Python's; a surface whose grid raises raises here too
        Kept::No if matches!(light_grid(&surface), Ok(None)) => return Ok(false),
        Kept::No => {}
    }
    Ok(spreads_kept(&format!("jobs/{job}/{SPREADS_NAME}")).await != Kept::Unknown)
}

/// The measures (the module's head) for build `number` of part `part`. Err where Python's `try` would catch.
pub(super) async fn measures(
    pool: &sqlx::PgPool,
    part: uuid::Uuid,
    number: i64,
    job_id: uuid::Uuid,
) -> Result<(), String> {
    let surface = match viewer(pool, job_id).await? {
        None => return Err(CHANGED.into()),
        Some(Viewer::Raises(e)) => return Err(e),
        Some(Viewer::Without) => return Ok(()),
        Some(Viewer::Surface(s)) if !py_compat::truthy(&s) => return Ok(()),
        Some(Viewer::Surface(s)) => s,
    };
    let facts = payload_facts_rs::port::summary_facts(Some(surface.clone()))?;
    if own_dict(&facts).is_some_and(|f| !f.is_empty()) {
        add_facts(pool, part, number, facts).await?;
    }
    let job = job_id.hyphenated().to_string();
    stored_grid(&job, &surface).await?;
    of_job(&job, &surface).await
}

/// `build_ledger.aadd_facts` (`DbLedger.aadd_facts`): under the part's ledger lock, the row by its number (KeyError
/// when gone), its facts `{**clean_facts(row.facts), **clean_facts(facts)}`, written when they changed.
async fn add_facts(
    pool: &sqlx::PgPool,
    part: uuid::Uuid,
    number: i64,
    facts: Value,
) -> Result<(), String> {
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)")
        .bind(crate::units::build_ledger_record::lock_key(part))
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    let row: Option<(uuid::Uuid, Option<Value>)> = sqlx::query_as(
        "SELECT part_builds.id, part_builds.facts FROM part_builds WHERE part_builds.session_id = $1 \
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
    let old = old.unwrap_or(Value::Null);
    let clean = |v: Value| -> Result<Map<String, Value>, String> {
        Ok(
            match super::unwrapped(build_ledger_record_rs::port::clean_facts(Some(v))?) {
                Value::Object(m) => m,
                _ => Map::new(),
            },
        )
    };
    let mut merged = clean(super::ported(&old))?;
    merged.extend(clean(facts)?);
    let merged = Value::Object(merged);
    if !super::same(&old, &merged) {
        sqlx::query(
            "UPDATE part_builds SET facts = $2::jsonb, updated_at = now() WHERE part_builds.id = $1",
        )
        .bind(id)
        .bind(stored_json::dumps(&stored_json::from_port(merged)))
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    }
    tx.commit().await.map_err(col)
}

/// An object kept in the store as `grid_payload._put_json` keeps it (`json.dumps(body, separators=(",", ":"))`); Err
/// with the store's words.
async fn put_json(key: &str, body: Value) -> Result<(), String> {
    let raw = stored_json::compact(&stored_json::from_port(body)).into_bytes();
    crate::storage::put_bytes(key, raw, "application/json").await
}

/// `grid_payload.stored_grid(job_id, surface=surface)`: the kept grid, else made now and kept (a grid that cannot be
/// kept is logged).
async fn stored_grid(job: &str, surface: &Value) -> Result<(), String> {
    let key = format!("jobs/{job}/{GRID_NAME}");
    match grid_kept(&key).await {
        Kept::Yes => return Ok(()),
        Kept::Raises => return Err("JSONDecodeError: the kept grid is not JSON".into()),
        Kept::Unknown => return Err(CHANGED.into()),
        Kept::No => {}
    }
    match light_grid(surface)? {
        Some(grid) => {
            if let Err(e) = put_json(&key, grid).await {
                eprintln!("grid payload not cached for {job} ({e})");
            }
            Ok(())
        }
        // (the thinning is Python's: decided before the cancel was counted)
        None => Err(CHANGED.into()),
    }
}

/// `plot_spreads.of_job(job_id, surface=surface)` (`stored`): the kept counts when they are this version's, else
/// counted now and kept (counts that cannot be kept are logged).
async fn of_job(job: &str, surface: &Value) -> Result<(), String> {
    let key = format!("jobs/{job}/{SPREADS_NAME}");
    match spreads_kept(&key).await {
        Kept::Yes => return Ok(()),
        Kept::Unknown => return Err(CHANGED.into()),
        Kept::No | Kept::Raises => {}
    }
    let got = spread_records_rs::port::spreads_of(Some(surface.clone()))?;
    let mut body = Map::new();
    body.insert("v".into(), json!(SPREADS_VERSION));
    if let Some(m) = own_dict(&got) {
        body.extend(m.clone());
    }
    if let Err(e) = put_json(&key, Value::Object(body)).await {
        eprintln!("spreads not kept at {key} ({e})");
    }
    Ok(())
}
