//! The mesh delivered last when it is a family's or study's build, as a reply owed's look_up_mesh reads it
//! (agents/intake/plan_reply._lookup_for): `build_mesh.adelivered_ref` names the part's newest delivered build when it
//! ran in no job (the ledger read through its sync), `mesh_lookup.delivered_index` reads that build's kept 3D view
//! (`studies/<id>/b<n>/viewer_data.json`, `run_context._read` -> `build_mesh.aviewer_payload`) and its place index
//! (`mesh_look.index_of`), and the lookup answers with the plan for the next run beside `mesh_look.look` on it
//! (rust/mesh-look-rs).
//!
//! Python's, decided from reads before the request is counted: a delivered study build whose view was never kept (the
//! read asks for it to be remade and waits for it: `build_mesh.ask_remake`), a view only Python's `json.loads` reads,
//! and a place index holding a number that is no finite float (`sorted` on NaN) or a text mesh-look-rs refuses.
//! Race-only: a build delivered, or a view removed, between the foresight and the lookup (said as the plan alone, or
//! as no index). Model-only: look_up_mesh arguments holding a text past U+10F800 (Python looks; the lookup raises here
//! and the plain sentence is said), or arguments only Python's `json.loads` reads (looked up as {} here).

use serde_json::{Value, json};
use turn_rs::port::{at, is_mapping};

use crate::units::build_ledger_record;

/// build_mesh.WITH_MESH, VIEW_FILE.
const WITH_MESH: [&str; 4] = ["passed", "notes", "concerns", "not_reviewed"];
const VIEW_FILE: &str = "viewer_data.json";

/// A delivered study build's kept view as `_study_view` meets it.
enum View {
    /// never kept: the read asks for a remake and waits (Python's)
    Missing,
    /// the store or `json.loads` raises: no index
    Raises,
    Got(Value),
}

/// `adelivered_ref`'s study label for the newest delivered build (number, study id), from (number, status, job,
/// study) rows; None when the newest ran in a job or there is none.
fn newest_study(rows: impl Iterator<Item = (i64, String, bool, String)>) -> Option<(i64, String)> {
    let mut top: Option<(i64, String, bool, String)> = None;
    for r in rows.filter(|r| WITH_MESH.contains(&r.1.as_str())) {
        if top.as_ref().is_none_or(|t| r.0 > t.0) {
            top = Some(r);
        }
    }
    top.filter(|t| !t.2 && !t.3.is_empty()).map(|t| (t.0, t.3))
}

/// The build's kept view (`_read_bytes`: `exists`, then the bytes).
async fn view(number: i64, study: &str) -> Result<View, String> {
    let key = format!("studies/{study}/b{number}/{VIEW_FILE}");
    match crate::storage::exists(&key).await {
        Err(_) => return Ok(View::Raises),
        Ok(false) => return Ok(View::Missing),
        Ok(true) => {}
    }
    let Ok(raw) = crate::storage::read_object(&key).await else {
        return Ok(View::Raises);
    };
    match crate::stored_json::loads_for_ports(&raw) {
        Some(v) => Ok(View::Got(v)),
        None => match crate::validation::py_json::loads(&raw) {
            crate::validation::py_json::Loaded::Invalid { .. } => Ok(View::Raises),
            _ => Err(format!("{key}: a view only Python reads")),
        },
    }
}

/// `mesh_look.index_of(viewer)` for a view that is a dict (`_object`), None otherwise.
fn index_in(v: &View) -> Result<Option<Value>, String> {
    match v {
        View::Got(v) if is_mapping(v) => mesh_look_rs::port::index_of(Some(v.clone())),
        _ => Ok(None),
    }
}

/// Whether a value holds a float that is no finite number (NaN, an infinity), or a text mesh-look-rs refuses
/// (U+10F800..U+10FFFF, its stand-ins for half of a surrogate pair).
fn not_held(v: &Value) -> bool {
    let refused = |t: &str| t.chars().any(|c| u32::from(c) >= 0x10_F800);
    match v {
        Value::Object(m) => {
            m.get("$num").is_some_and(|n| n != "-0")
                || m.keys().any(|k| refused(k))
                || m.values().any(not_held)
        }
        Value::Array(a) => a.iter().any(not_held),
        Value::String(t) => refused(t),
        _ => false,
    }
}

/// Before counting: Ok when what the lookup would read of a delivered study build is Rust's to read, Err (why) when it
/// is Python's. The ledger's sync runs in a transaction rolled back (nothing written).
pub(super) async fn foresee(sid: &str) -> Result<(), String> {
    let Ok(id) = uuid::Uuid::parse_str(sid) else {
        return Ok(());
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    let rows = build_ledger_record::sync_in(&mut tx, id).await;
    tx.rollback().await.map_err(|e| e.to_string())?;
    let rows = rows?.unwrap_or_default();
    let rows = rows.into_iter().map(|r| {
        (
            r.number,
            r.status,
            r.job_id.is_some(),
            r.study_id.unwrap_or_default(),
        )
    });
    let Some((number, study)) = newest_study(rows) else {
        return Ok(());
    };
    let got = view(number, &study).await?;
    if matches!(got, View::Missing) {
        return Err("a delivered study build whose view is remade on reading (ask_remake)".into());
    }
    if index_in(&got)?.is_some_and(|i| not_held(&i)) {
        return Err(
            "a delivered study build whose index holds NaN, an infinity or a text past U+10F800"
                .into(),
        );
    }
    Ok(())
}

/// After counting, in a lookup: None when the mesh delivered last is no study build (the plan alone is said), else the
/// place index of its kept view (None for none). The builds are read through the ledger's sync, its writes Python's.
pub(super) async fn delivered_index(sid: &str) -> Option<Option<Value>> {
    let id = uuid::Uuid::parse_str(sid).ok()?;
    let builds = match build_ledger_record::builds(id).await {
        Ok(b) => b,
        Err(e) => {
            eprintln!("build mesh: the builds of {sid} were not read ({e})");
            return None;
        }
    };
    let text = |b: &Value, k: &str| at(b, k).ok().and_then(|v| v.as_str().map(str::to_owned));
    let rows = builds.iter().filter_map(|b| {
        let number = at(b, "number").ok()?.as_i64()?;
        let job = at(b, "job_id").is_ok_and(|j| vocabulary_rs::port::truthy(&j));
        Some((
            number,
            text(b, "status")?,
            job,
            text(b, "study_id").unwrap_or_default(),
        ))
    });
    let (number, study) = newest_study(rows)?;
    let got = match view(number, &study).await {
        Ok(View::Missing) => {
            eprintln!(
                "plan reply: a study build's view went before the lookup read it - said as none (race)"
            );
            View::Raises
        }
        Ok(v) => v,
        Err(e) => {
            eprintln!("plan reply: {e} - said as none (race)");
            View::Raises
        }
    };
    Some(index_in(&got).unwrap_or_else(|e| {
        eprintln!("plan reply: the delivered view's index not read ({e})");
        None
    }))
}

/// The lookup's answer after a study build: the plan for the next run beside the delivered mesh at the place asked.
pub(super) fn with_delivered(
    planned: Value,
    index: Option<Value>,
    args: &Value,
) -> Result<Value, String> {
    let looked = mesh_look_rs::port::look(index, Some(args.clone()))?;
    Ok(json!({"planned_for_the_next_run": planned, "in_the_mesh_delivered_last": looked}))
}
