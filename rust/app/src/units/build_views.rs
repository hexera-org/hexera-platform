//! A build's stored view, wherever its mesh is kept (`application/build_mesh.py`: under its job, or under its study),
//! and what is served from it: `GET /parts/{sid}/builds/{n}/surface`, `/grid-surface`, `/compare/{name}.png`
//! (`api/v1/workspace/surface.py`), `/spreads` and `/histogram` (`api/v1/workspace/builds.py`,
//! `application/build_spreads.py`, `render/plot_spreads.stored`). Thinning a view past `GRID_MAX_FACES` is the
//! geometry service's (rust/DECISIONS.md ADR-012).

use std::time::{Duration, Instant};

use axum::body::Body;
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use py_compat::{iterate, to_str, truthy};
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::{Remake, ask_remake, builds, known, placed, respond};
use crate::auth::Principal;
use crate::python_api;
use crate::stored_json::{self, dict};
use crate::units::projects::job_status;

const STORE_DOWN: &str = "The mesh view is not reachable right now. Try again in a moment.";
const NUMBERS_DOWN: &str = "The mesh's numbers are not reachable right now. Try again in a moment.";
/// `GRID_MAX_FACES`: the most faces the Compare grid draws.
const GRID_MAX_FACES: i64 = 300_000;
/// `VERSION` of the counts kept beside a mesh.
const SPREADS_VERSION: i64 = 1;
/// How long a read waits for a view being made, and how often it looks.
const REMAKE_WAIT: Duration = Duration::from_secs(150);
const REMAKE_POLL: Duration = Duration::from_secs(2);

/// A refusal's status and words, or the route's blameless 500.
pub(super) enum Refusal {
    Said(StatusCode, String),
    Failed(String),
}

type Served<T> = Result<T, Refusal>;

impl From<String> for Refusal {
    fn from(e: String) -> Self {
        Self::Failed(e)
    }
}

fn missing(words: String) -> Refusal {
    Refusal::Said(StatusCode::NOT_FOUND, words)
}

fn unavailable(words: &str) -> Refusal {
    Refusal::Said(StatusCode::SERVICE_UNAVAILABLE, words.into())
}

/// `v[key] or ""` of a build, as text.
fn text(build: &Value, key: &str) -> String {
    build
        .get(key)
        .filter(|v| truthy(v))
        .map_or_else(String::new, to_str)
}

/// `BuildMesh`: where one build's mesh is kept.
struct Mesh {
    number: i64,
    job: Option<uuid::Uuid>,
    study: String,
}

impl Mesh {
    /// `mesh_of`: under its job, else under its study when a worker delivered it; none when it has none to read.
    fn of(build: &Value) -> Result<Option<Self>, String> {
        let number = build["number"].as_i64().ok_or("a build without a number")?;
        let job = text(build, "job_id");
        if !job.is_empty() {
            let job = uuid::Uuid::parse_str(&job).map_err(|e| e.to_string())?;
            let study = String::new();
            return Ok(Some(Self {
                number,
                job: Some(job),
                study,
            }));
        }
        let study = text(build, "study_id");
        let delivered = delivered(&text(build, "status")) && !study.is_empty();
        Ok(delivered.then_some(Self {
            number,
            job: None,
            study,
        }))
    }

    fn key(&self, name: &str) -> String {
        match self.job {
            Some(job) => format!("jobs/{job}/{name}"),
            None => format!("studies/{}/b{}/{name}", self.study, self.number),
        }
    }

    fn job_id(&self) -> String {
        self.job.map_or_else(String::new, |j| j.to_string())
    }

    fn label(&self) -> String {
        match self.job {
            Some(job) => job.to_string(),
            None => format!("study:{}:b{}", self.study, self.number),
        }
    }
}

/// `WITH_MESH`: the builds that delivered a mesh.
fn delivered(status: &str) -> bool {
    matches!(status, "passed" | "notes" | "concerns" | "not_reviewed")
}

/// The part's build `n` (its owner checked by the caller).
async fn build(sid: uuid::Uuid, n: i64) -> Result<Option<Value>, String> {
    let all = placed(sid, builds(sid).await?).await?;
    Ok(all.into_iter().find(|b| b["number"] == json!(n)))
}

/// `_mesh_of`: where build `n`'s mesh is, or why it has none.
async fn mesh(sid: uuid::Uuid, n: i64) -> Served<Mesh> {
    let Some(b) = build(sid, n).await? else {
        return Err(missing("There is no such build on this part.".into()));
    };
    match Mesh::of(&b)? {
        Some(m) => Ok(m),
        None if text(&b, "status") == "building" => Err(missing(
            "This build is still building: its mesh is shown when it ends.".into(),
        )),
        None => Err(no_mesh()),
    }
}

fn no_mesh() -> Refusal {
    missing("This build delivered no mesh to show.".into())
}

// ------------------------------------------------------------------------------------- the payloads
/// Why a study build's view was not read.
enum Unread {
    BeingMade,
    NotMade(String),
    Store(String),
}

impl From<String> for Unread {
    fn from(e: String) -> Self {
        Self::Store(e)
    }
}

/// `_read_json`: the stored dict, or none when there is no object (or no dict in it).
async fn read_json(key: &str) -> Result<Option<Value>, String> {
    if !crate::storage::exists(key).await? {
        return Ok(None);
    }
    let raw = crate::storage::get_bytes(key).await?;
    let got = stored_json::loads(&raw).ok_or("the stored object is not JSON")?;
    Ok(Some(got).filter(|v| dict(v).is_some()))
}

/// `exists` then `get_bytes`: the stored object's bytes, none when there is no object.
async fn read_bytes(key: &str) -> Result<Option<Vec<u8>>, String> {
    if !crate::storage::exists(key).await? {
        return Ok(None);
    }
    Ok(Some(crate::storage::get_bytes(key).await?))
}

/// `grid_payload.viewer_bytes`: a job's stored view as stored, by its artifact row.
async fn job_bytes(job: uuid::Uuid) -> Result<Option<Vec<u8>>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query("SELECT artifacts.storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = 'viewer_data'")
        .bind(job)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    if rows.len() > 1 {
        return Err("MultipleResultsFound: more than one view is stored".into());
    }
    let Some(row) = rows.first() else {
        return Ok(None);
    };
    let key: String = row.try_get("storage_key").map_err(|e| e.to_string())?;
    Ok(Some(crate::storage::get_bytes(&key).await?))
}

/// `build_mesh.aheld`: the build's view held once (`_study_view` for a study build: asked for once and waited for),
/// none when there is none or it holds no dict.
async fn held_of(m: &Mesh, wait: Duration) -> Result<Option<stored_json::Held>, Unread> {
    let raw = if let Some(job) = m.job {
        job_bytes(job).await?
    } else {
        let view = m.key("viewer_data.json");
        let seen = |got: Vec<u8>| {
            if let Ok(mut k) = known().lock() {
                k.insert(m.label());
            }
            Some(got)
        };
        match read_bytes(&view).await? {
            Some(got) => seen(got),
            None => {
                ask_remake(&m.study, m.number).await?;
                let asked = Instant::now();
                loop {
                    if let Some(why) = Remake::of(&m.study, m.number).await.failed() {
                        return Err(Unread::NotMade(why));
                    }
                    if asked.elapsed() >= wait {
                        return Err(Unread::BeingMade);
                    }
                    tokio::time::sleep(REMAKE_POLL).await;
                    if let Some(got) = read_bytes(&view).await? {
                        break seen(got);
                    }
                }
            }
        }
    };
    let Some(raw) = raw else { return Ok(None) };
    let held = stored_json::Held::new(raw).map_err(Unread::Store)?;
    Ok(dict(&held.data).is_some().then_some(held))
}

/// `_read(m, read)`'s refusals for a view that cannot be read.
fn unread_view(m: &Mesh, e: Unread) -> Refusal {
    match e {
        Unread::BeingMade => unavailable(
            "The 3D view of this build is being made from its mesh. Try again in a minute.",
        ),
        Unread::NotMade(why) => {
            match build_slots_rs::port::this_build(json!(why), "this build".into()) {
                Ok(why) => missing(format!(
                    "The 3D view of this build could not be made: {why}. Its downloads have the full mesh."
                )),
                Err(e) => Refusal::Failed(e),
            }
        }
        Unread::Store(e) => {
            eprintln!("workspace mesh view unreadable for {}: {e}", m.label());
            unavailable(STORE_DOWN)
        }
    }
}

/// `grid_payload.viewer_payload`: a job's stored view, by its artifact row.
async fn job_payload(job: uuid::Uuid) -> Result<Option<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query("SELECT artifacts.storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = 'viewer_data'")
        .bind(job)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    if rows.len() > 1 {
        return Err("MultipleResultsFound: more than one view is stored".into());
    }
    let Some(row) = rows.first() else {
        return Ok(None);
    };
    let key: String = row.try_get("storage_key").map_err(|e| e.to_string())?;
    let raw = crate::storage::get_bytes(&key).await?;
    let got = stored_json::loads(&raw).ok_or("the stored view is not JSON")?;
    Ok(Some(got).filter(|v| dict(v).is_some()))
}

/// `aviewer_payload`: the build's view; a study build's that was never kept is asked for once and waited for.
async fn payload(m: &Mesh, wait: Duration) -> Result<Option<Value>, Unread> {
    if let Some(job) = m.job {
        return Ok(job_payload(job).await?);
    }
    let view = m.key("viewer_data.json");
    let seen = |got: Value| {
        if let Ok(mut k) = known().lock() {
            k.insert(m.label());
        }
        Some(got)
    };
    if let Some(got) = read_json(&view).await? {
        return Ok(seen(got));
    }
    ask_remake(&m.study, m.number).await?;
    let asked = Instant::now();
    loop {
        if let Some(why) = Remake::of(&m.study, m.number).await.failed() {
            return Err(Unread::NotMade(why));
        }
        if asked.elapsed() >= wait {
            return Err(Unread::BeingMade);
        }
        tokio::time::sleep(REMAKE_POLL).await;
        if let Some(got) = read_json(&view).await? {
            return Ok(seen(got));
        }
    }
}

/// `_surface_of`: the view's surface, or the refusal in words. (A surface that is no dict is the caller's to refuse.)
async fn surface_of(m: &Mesh) -> Served<Value> {
    let got = match payload(m, REMAKE_WAIT).await {
        Ok(got) => got,
        Err(Unread::BeingMade) => {
            return Err(unavailable(
                "The 3D view of this build is being made from its mesh. Try again in a minute.",
            ));
        }
        Err(Unread::NotMade(why)) => {
            let why = build_slots_rs::port::this_build(json!(why), "this build".into())?;
            return Err(missing(format!(
                "The 3D view of this build could not be made: {why}. Its downloads have the full mesh."
            )));
        }
        Err(Unread::Store(e)) => {
            eprintln!("workspace surface unreadable for {}: {e}", m.label());
            return Err(unavailable(STORE_DOWN));
        }
    };
    let surface = got.and_then(|d| dict(&d)?.get("surface").cloned());
    surface.filter(truthy).ok_or_else(no_mesh)
}

/// `{"job_id", "build", **view}` without the place index, which is the chat's own.
fn headed(m: &Mesh, n: i64, view: &Map<String, Value>) -> Map<String, Value> {
    let mut out = Map::new();
    out.insert("job_id".into(), json!(m.job_id()));
    out.insert("build".into(), json!(n));
    for (k, v) in view.iter().filter(|(k, _)| *k != "place_index") {
        out.insert(k.clone(), v.clone());
    }
    out
}

/// `build_surface`: the stored view held once (`aheld`), which way is up, and its groups; the held view puts its long
/// texts back as stored (`_sent`: `held.pieces(with_regions(out))`).
pub(super) async fn surface(sid: uuid::Uuid, n: i64) -> Served<(Value, stored_json::Held)> {
    let m = mesh(sid, n).await?;
    let held = held_of(&m, REMAKE_WAIT)
        .await
        .map_err(|e| unread_view(&m, e))?
        .ok_or_else(no_mesh)?;
    let up = job_status::stored_up_axis(&sid.to_string()).await;
    let surface = held
        .data
        .get("surface")
        .filter(|s| truthy(s))
        .ok_or_else(no_mesh)?;
    let surface = dict(surface).ok_or_else(|| "the surface is not a dict".to_owned())?;
    let mut out = headed(&m, n, surface);
    if let Some(up) = up {
        out.insert("up_axis".into(), json!(up));
    }
    let out = view_shape_rs::port::with_regions(&mut Value::Object(out))?;
    Ok((out, held))
}

/// `build_quality`: every measure build `n`'s mesh can be coloured by, and with `metric` that measure's per-face values.
pub(super) async fn quality(sid: uuid::Uuid, n: i64, metric: &str) -> Served<Value> {
    let m = mesh(sid, n).await?;
    let surface = surface_of(&m).await?;
    let mut out = Map::new();
    out.insert("job_id".into(), json!(m.job_id()));
    out.insert("build".into(), json!(n));
    out.insert(
        "metrics".into(),
        json!(quality_metrics_rs::port::available(Some(surface.clone()))?),
    );
    if !metric.is_empty() {
        let Some(got) = quality_metrics_rs::port::field(Some(surface), metric.to_owned())? else {
            let what = metric.replace('_', " ");
            return Err(missing(format!(
                "This build has no per-element {what} to colour its mesh by."
            )));
        };
        out.insert("field".into(), got);
    }
    Ok(Value::Object(out))
}

// ------------------------------------------------------------------------------------- the light grid
/// `grid_of` of a view under the cap: the view as it is, saying so. None past the cap (the thinning is geometry).
fn unthinned(surface: &Value) -> Result<Option<Value>, String> {
    let served = view_shape_rs::port::for_workspace(surface.clone())?;
    let mut out = dict(&served).cloned().ok_or("the surface is not a dict")?;
    let patches = out.get("patches").filter(|p| truthy(p));
    let mut faces = 0i64;
    for p in patches.map_or(Ok(Vec::new()), iterate)? {
        let drawn = |k: &str| dict(&p)?.get(k)?.as_i64();
        faces += drawn("face_count")
            .or_else(|| drawn("tri_count"))
            .unwrap_or(0);
    }
    if faces > GRID_MAX_FACES {
        return Ok(None);
    }
    out.insert("grid".into(), json!({"thinned": false, "faces": faces}));
    Ok(Some(Value::Object(out)))
}

/// An answer kept beside the mesh for the next ask; one that cannot be kept is served all the same.
async fn keep(key: &str, body: &Value) {
    let raw = stored_json::compact(body).into_bytes();
    if let Err(e) = crate::storage::put_bytes(key, raw, "application/json").await {
        eprintln!("not kept at {key}: {e}");
    }
}

/// `build_grid_surface`: the kept grid held once (`grid_held_at`), else made now from the view and held as written.
pub(super) async fn grid(sid: uuid::Uuid, n: i64) -> Served<(Value, stored_json::Held)> {
    let m = mesh(sid, n).await?;
    let key = m.key("viewer_grid.json");
    let kept = match read_bytes(&key)
        .await
        .and_then(|raw| raw.map(stored_json::Held::new).transpose())
    {
        Ok(kept) => kept.filter(|g| {
            dict(&g.data).is_some() && g.data.get("patches").is_some_and(|p| !p.is_null())
        }),
        Err(e) => {
            eprintln!("grid payload cache unreadable for {}: {e}", m.label());
            None
        }
    };
    let held = match kept {
        Some(held) => held,
        None => {
            let surface = surface_of(&m).await?;
            let grid = made(&m, &key, &surface).await.map_err(|e| {
                eprintln!("workspace grid unreadable for {}: {e}", m.label());
                unavailable(STORE_DOWN)
            })?;
            // (`Held(grid)`: the grid as `_json_bytes` wrote it)
            stored_json::Held::new(stored_json::compact(&grid).into_bytes()).map_err(|e| {
                eprintln!("workspace grid unreadable for {}: {e}", m.label());
                unavailable(STORE_DOWN)
            })?
        }
    };
    let grid = dict(&held.data).ok_or_else(|| "the grid is not a dict".to_owned())?;
    let mut out = Value::Object(headed(&m, n, grid));
    let out = view_shape_rs::port::with_regions(&mut out)?;
    Ok((out, held))
}

/// The grid made from the view and kept; past the cap the geometry service does both.
async fn made(m: &Mesh, key: &str, surface: &Value) -> Result<Value, String> {
    if let Some(grid) = unthinned(surface)? {
        keep(key, &grid).await;
        return Ok(grid);
    }
    let args = json!({"job_id": m.job_id(), "study_id": m.study, "number": m.number});
    let got = crate::geometry::call_within("view_grid", &args, 300).await?;
    let text = got.as_str().ok_or("the geometry service made no grid")?;
    stored_json::loads(text.as_bytes()).ok_or_else(|| "the grid is not JSON".into())
}

// ------------------------------------------------------------------------------------- a comparison's picture
/// `PICTURE_NAME`: `^[a-z0-9][a-z0-9_-]{0,79}$` (`$` also before a final newline).
fn picture_name(name: &str) -> bool {
    let name = name.strip_suffix('\n').unwrap_or(name);
    let plain = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    name.len() <= 80
        && name.bytes().next().is_some_and(plain)
        && name.bytes().all(|b| plain(b) || b == b'_' || b == b'-')
}

/// `build_compare_picture`: a comparison's same-camera picture of the build.
pub(super) async fn picture(sid: uuid::Uuid, n: i64, name: &str) -> Served<Response> {
    let m = mesh(sid, n).await?;
    let key = m.key(&format!("compare/{name}.png"));
    let kept = async {
        if picture_name(name) && crate::storage::exists(&key).await? {
            return crate::storage::get_bytes(&key).await.map(Some);
        }
        Ok::<_, String>(None)
    };
    let png = kept.await.map_err(|e| {
        eprintln!("compare picture unreadable for {}: {e}", m.label());
        unavailable(STORE_DOWN)
    })?;
    let Some(png) = png.filter(|p| !p.is_empty()) else {
        return Err(missing(
            "That comparison picture is not there any more. Ask Opus to compare again.".into(),
        ));
    };
    Ok(png_answer(png))
}

/// `Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})`.
fn png_answer(png: Vec<u8>) -> Response {
    let mut res = (StatusCode::OK, Body::from(png)).into_response();
    let h = res.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static("image/png"));
    let day = HeaderValue::from_static("private, max-age=86400");
    h.insert(header::CACHE_CONTROL, day);
    res.extensions_mut().insert(python_api::AnsweredHere);
    python_api::with_security_headers(res)
}

// ------------------------------------------------------------------------------------- a picture posted in the chat
/// `chat_pictures.NAME`: `^p-[a-f0-9]{16}$` (`$` also before a final newline).
fn chat_picture_name(name: &str) -> bool {
    let name = name.strip_suffix('\n').unwrap_or(name);
    let hex = |b: u8| b.is_ascii_digit() || (b'a'..=b'f').contains(&b);
    name.len() == 18 && name.starts_with("p-") && name.bytes().skip(2).all(hex)
}

/// `part_picture`: a picture Opus drew and posted in this part's chat (`chat_pictures.get`: a bad name is none).
pub(super) async fn part_picture(sid: uuid::Uuid, name: &str) -> Served<Response> {
    let key = format!("sessions/{}/chat_pictures/{name}.png", sid.hyphenated());
    let kept = async {
        if chat_picture_name(name) && crate::storage::exists(&key).await? {
            return crate::storage::get_bytes(&key).await.map(Some);
        }
        Ok::<_, String>(None)
    };
    let png = kept.await.map_err(|e| {
        eprintln!("chat picture unreadable for {sid}: {e}");
        unavailable(STORE_DOWN)
    })?;
    let Some(png) = png.filter(|p| !p.is_empty()) else {
        return Err(missing(
            "That picture is not there any more. Ask Opus to draw it again.".into(),
        ));
    };
    Ok(png_answer(png))
}

/// `render/stage_views.FILES`: the light views a build's rounds keep.
const STAGE_FILES: [&str; 4] = ["surface", "volume_cut", "far_field", "layers"];

/// `render/stage_views.BUILD_ID_RE.match`: `^[A-Za-z0-9_.-]{1,40}$` (its `$` also before a final newline).
fn stage_build_id(id: &str) -> bool {
    let id = id.strip_suffix('\n').unwrap_or(id);
    (1..=40).contains(&id.chars().count())
        && id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c))
}

/// `build_stage_view`: one step's light view of one round of this build, gzipped JSON as stored.
pub(super) async fn stage_view(
    sid: uuid::Uuid,
    n: i64,
    build_id: &str,
    name: &str,
) -> Served<Response> {
    if !STAGE_FILES.contains(&name) || !stage_build_id(build_id) {
        return Err(missing("There is no such view of this build.".into()));
    }
    // (a running build's view is a finished step's: each is kept only as its step ends - main #642)
    let build = listed(sid, n).await?;
    let job = text(&build, "job_id");
    if job.is_empty() {
        return Err(missing("This build has no mesh yet.".into()));
    }
    let job = uuid::Uuid::parse_str(&job).map_err(|e| e.to_string())?;
    let key = artifact_keys_rs::port::stage_view_key(
        job.hyphenated().to_string(),
        build_id.to_owned(),
        name.to_owned(),
    )?;
    let Ok(data) = crate::storage::get_bytes(&key).await else {
        return Err(missing(format!(
            "Build #{n} kept no {} view of that round.",
            name.replace('_', " ")
        )));
    };
    // (streamed from the store: no Content-Length)
    let mut res = (StatusCode::OK, python_api::in_pieces_body(data)).into_response();
    let h = res.headers_mut();
    h.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    h.insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
    h.insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static("private, max-age=3600"),
    );
    res.extensions_mut().insert(python_api::AnsweredHere);
    Ok(python_api::with_security_headers(res))
}

// ------------------------------------------------------------------------------------- the graph
/// `build_graph_detail.LIGHT_KINDS`: each light view's kind and the stage-view file it is drawn from, in its order.
const LIGHT_FILES: [(&str, &str); 5] = [
    ("round_quality", "surface"),
    ("volume_cut", "volume_cut"),
    ("layer_cover", "layers"),
    ("far_field_box", "far_field"),
    ("round_surface", "surface"),
];

/// A stored JSON object, or none: not there, not reachable, not JSON or not a dict (the graph stands without it).
async fn stored_dict(key: &str) -> Option<Value> {
    let raw = crate::storage::get_bytes(key).await.ok()?;
    stored_json::loads_for_ports(&raw).filter(|v| dict(v).is_some())
}

/// `build_graph.read_check`: the part's stored geometry check (`scout.json`), none before the scout was queued.
pub(super) async fn read_check(sid: &str) -> Option<Value> {
    stored_dict(&format!("sessions/{sid}/geometry_check/scout.json")).await
}

/// `builds._stored_check_views`: which of the part's check views the scout stored, one existence call each (a store
/// not reachable ends the look-up with what was found).
async fn stored_check_views(sid: &str) -> Vec<&'static str> {
    let mut out = Vec::new();
    for (kind, name) in [("cad_skin", "skin.json"), ("findings", "edge_health.json")] {
        match crate::storage::exists(&format!("sessions/{sid}/geometry_check/{name}")).await {
            Ok(true) => out.push(kind),
            Ok(false) => {}
            Err(e) => {
                eprintln!("build graph: the check views were not looked up: {e}");
                break;
            }
        }
    }
    out
}

/// `build_graph.read_trace`: the run's trace, none when it kept none.
async fn read_trace(job: &str) -> Option<Value> {
    let key = artifact_keys_rs::port::build_trace_key(job.to_owned()).ok()?;
    stored_dict(&key).await
}

/// `build_graph.aevents`: the run's event log as the run box replays it, `[]` when it is gone or unreachable.
async fn events(job: &str) -> Vec<String> {
    let prefix = python_api::optional_env("REDIS_KEY_PREFIX", "");
    let key = format!("{prefix}jobs:{job}:eventlog");
    let read = async {
        // `RedisEventSubscription.backlog`: `_get_async_redis()`, `async_client(decode_responses=True)`
        let client = crate::redis_client::open_profile(crate::redis_client::ASYNC)
            .map_err(|e| e.to_string())?;
        let mut conn = client
            .get_multiplexed_async_connection()
            .await
            .map_err(|e| e.to_string())?;
        redis::cmd("LRANGE")
            .arg(&key)
            .arg(0)
            .arg(-1)
            .query_async::<Vec<String>>(&mut conn)
            .await
            .map_err(|e| e.to_string())
    };
    read.await.unwrap_or_else(|e: String| {
        eprintln!("build graph: the run's log was not read: {e}");
        Vec::new()
    })
}

/// `stage_views.read_index`: {build: {file: bytes}} of the views a run kept, each build id as `BUILD_ID_RE` allows and
/// each file one of `FILES` with an integer size; `{}` when none.
async fn read_index(job: &str) -> Map<String, Value> {
    let Ok(key) = artifact_keys_rs::port::stage_views_index_key(job.to_owned()) else {
        return Map::new();
    };
    let Some(got) = stored_dict(&key).await else {
        return Map::new();
    };
    let whole = |n: &Value| n.is_boolean() || n.is_i64() || n.is_u64() || n.get("$int").is_some();
    let mut out = Map::new();
    for (b, v) in dict(&got).into_iter().flatten() {
        let Some(files) = dict(v).filter(|_| stage_build_id(b)) else {
            continue;
        };
        // `int(n)`: a bool is 0 or 1; a long integer keeps its digits
        let kept = files
            .iter()
            .filter(|(k, n)| STAGE_FILES.contains(&k.as_str()) && whole(n))
            .map(|(k, n)| {
                (
                    k.clone(),
                    n.as_bool()
                        .map_or_else(|| n.clone(), |b| json!(u8::from(b))),
                )
            });
        out.insert(b.clone(), Value::Object(kept.collect()));
    }
    out
}

/// `builds.view_refs`: the stored views of the part at each step, view kind -> url.
fn view_refs(
    sid: &str,
    build: &Value,
    check_views: &[&str],
    job_keys: &[String],
    outputs: &Value,
    light: Option<&Map<String, Value>>,
) -> Map<String, Value> {
    let mut refs = Map::new();
    let mut put = |kind: String, url: String| {
        refs.insert(kind, Value::String(url));
    };
    let check = format!("/api/v1/geometry/{sid}/check");
    if check_views.contains(&"cad_pictures") {
        put("cad_pictures".into(), check.clone());
    }
    if check_views.contains(&"cad_skin") {
        put("cad_skin".into(), format!("{check}/skin"));
    }
    if check_views.contains(&"findings") {
        put("findings".into(), format!("{check}/edge-health"));
    }
    let job = text(build, "job_id");
    let has = |key: &str| job_keys.iter().any(|k| k == key);
    if !job.is_empty() && has("repair_viewer") {
        put(
            "repair_surfaces".into(),
            format!("/api/v1/simulation/{job}/repair/surfaces"),
        );
    }
    let done = text(build, "status") != "building";
    let n = build.get("number").map_or_else(|| "None".into(), to_str);
    let mesh = iterate(outputs)
        .unwrap_or_default()
        .iter()
        .any(|o| o.get("kind") == Some(&json!("mesh")));
    if done && mesh {
        let surface = format!("/api/v1/parts/{sid}/builds/{n}/surface");
        put("surface_mesh".into(), surface.clone());
        put("quality_colours".into(), surface);
        if !job.is_empty() && has("viewer_section") {
            put(
                "section".into(),
                format!("/api/v1/simulation/{job}/section.bin"),
            );
        }
    }
    // THE LIGHT VIEWS of every build of the run, each stored as its step ended (a running build's too)
    if let Some(light) = light.filter(|l| !l.is_empty()) {
        for (bid, files) in light {
            for (kind, name) in LIGHT_FILES {
                if let Some(bytes) = files.get(name) {
                    // `?v={files[name]}`: the stored size, so a view kept again is fetched again
                    let v = bytes
                        .get("$int")
                        .and_then(Value::as_str)
                        .map_or_else(|| bytes.to_string(), str::to_owned);
                    let url =
                        format!("/api/v1/parts/{sid}/builds/{n}/stage-views/{bid}/{name}?v={v}");
                    put(format!("{kind}@{bid}"), url);
                }
            }
        }
    }
    refs
}

/// `build_graph`: what this build really did, as the pipeline canvas draws it.
pub(super) async fn graph(p: &Principal, sid: uuid::Uuid, n: i64) -> Served<Value> {
    let build = listed(sid, n).await?;
    Ok(graph_of(p, sid, &build, None, true).await?)
}

/// `build_graph_of`: the graph of one build from its records - its ledger row, its run's trace and event log, the
/// part's geometry check, the job's repair section and files, and which views of the part are stored. `known`: the
/// part's check already read (a study's builds share it, and look up no check views); `links`: sign the files' links
/// (a family's canvas only names them). A record not there is a smaller graph, never an error.
pub(super) async fn graph_of(
    p: &Principal,
    sid: uuid::Uuid,
    build: &Value,
    known: Option<&Option<Value>>,
    links: bool,
) -> Result<Value, String> {
    let sid_text = sid.hyphenated().to_string();
    let job = text(build, "job_id");
    let building = text(build, "status") == "building";
    let (check, mut check_views) = match known {
        Some(check) => (check.clone(), Vec::new()),
        None => (
            read_check(&sid_text).await,
            stored_check_views(&sid_text).await,
        ),
    };
    let records = async {
        if !job.is_empty() {
            // `_job_id`: `uuid.UUID(job_id)` (the ledger keeps the id the service wrote, never non-ASCII)
            let id = crate::validation::stdlib_uuid(&job)
                .flatten()
                .ok_or("ValueError: badly formed hexadecimal UUID string")?;
            job_status::job_records(p, id, links && !building).await
        } else if let Some(study) = build["study_id"].as_str().filter(|s| !s.is_empty()) {
            let n = build["number"]
                .as_i64()
                .ok_or("TypeError: the build's number is not an int")?;
            let (engine, rows) = super::study_files(study, n).await?;
            let files = if links {
                job_status::offered(&engine, rows.into_iter())?
            } else {
                job_status::labelled(&engine, rows.into_iter())?
            };
            Ok((None, files, Vec::new()))
        } else {
            Ok((None, json!([]), Vec::new()))
        }
    };
    let (trace, log, records) = tokio::join!(
        async {
            if job.is_empty() {
                None
            } else {
                read_trace(&job).await
            }
        },
        async {
            if job.is_empty() {
                Vec::new()
            } else {
                events(&job).await
            }
        },
        records,
    );
    let (repair, outputs, keys) = records?;
    if check
        .as_ref()
        .and_then(|c| c.get("snapshots"))
        .is_some_and(truthy)
    {
        check_views.push("cad_pictures");
    }
    let (light, looks) = if !job.is_empty() {
        tokio::join!(async { Some(read_index(&job).await) }, async {
            Some(read_looks(&job).await)
        })
    } else {
        (None, None)
    };
    let refs = view_refs(
        &sid_text,
        build,
        &check_views,
        &keys,
        &outputs,
        light.as_ref(),
    );
    let now = chrono::Utc::now()
        .format("%Y-%m-%dT%H:%M:%S%.6f+00:00")
        .to_string();
    build_graph_rs::port::graph_of(
        build.clone(),
        trace,
        Some(json!(log)),
        check,
        repair,
        Some(outputs),
        Some(json!(now)),
        Some(Value::Object(refs)),
        looks,
    )
    .map(stored_json::from_port)
}

/// `stage_looks.read`: {build (or "part"): {step: look}} a run kept, `{}` when none.
async fn read_looks(job: &str) -> Value {
    let Ok(key) = artifact_keys_rs::port::stage_looks_key(job.to_owned()) else {
        return json!({});
    };
    let Some(got) = stored_dict(&key).await else {
        return json!({});
    };
    let kept: Map<String, Value> = dict(&got)
        .into_iter()
        .flatten()
        .filter(|(_, v)| turn_rs::port::dicts::items_of(v).is_some())
        .map(|(b, v)| (b.clone(), v.clone()))
        .collect();
    Value::Object(kept)
}

// ------------------------------------------------------------------------------------- the spreads
/// `plot_spreads.stored`: the counts kept beside the mesh, else made from a job's view and kept.
async fn counted(m: &Mesh) -> Result<Option<Value>, String> {
    let key = m.key("viewer_spreads.json");
    match read_json(&key).await {
        Ok(Some(got)) if super::py_eq(&got["v"], &json!(SPREADS_VERSION)) => {
            let part = |k: &str| got.get(k).cloned();
            if let (Some(d), Some(all), Some(note)) =
                (part("default"), part("measures"), part("note"))
            {
                return Ok(Some(json!({"default": d, "measures": all, "note": note})));
            }
        }
        Ok(_) => {}
        Err(e) => eprintln!("kept spreads unreadable at {key}: {e}"),
    }
    let Some(job) = m.job else {
        return Ok(None);
    };
    let view = job_payload(job).await?;
    let surface = view.and_then(|d| dict(&d)?.get("surface").cloned());
    let Some(surface) = surface.filter(truthy) else {
        return Ok(None);
    };
    let got = spread_records_rs::port::spreads_of(Some(surface))?;
    let mut body = Map::new();
    body.insert("v".into(), json!(SPREADS_VERSION));
    body.extend(dict(&got).cloned().unwrap_or_default());
    keep(&key, &Value::Object(body)).await;
    Ok(Some(got))
}

/// `spreads_for`: how the build's elements are spread over every number measured on them, or why there is nothing to
/// plot. A store that cannot be read is said so.
async fn spreads_for(b: &Value) -> Served<Value> {
    let n = b["number"]
        .as_i64()
        .ok_or("a build without a number".to_owned())?;
    let (status, study) = (text(b, "status"), text(b, "study_id"));
    let no_job = text(b, "job_id").is_empty();
    let none = |note: String| json!({"build": n, "default": null, "measures": [], "note": note});
    if status == "building" {
        return Ok(none("This build is still building.".into()));
    }
    // (a study build's counts are looked for whatever its status)
    let place = if no_job {
        (!study.is_empty()).then(|| Mesh {
            number: n,
            job: None,
            study: study.clone(),
        })
    } else {
        Mesh::of(b)?
    };
    let got = match &place {
        Some(m) => counted(m).await.map_err(|e| {
            eprintln!("spreads unreadable for build {n}: {e}");
            unavailable(NUMBERS_DOWN)
        })?,
        None => None,
    };
    let Some(got) = got else {
        return Ok(none(if no_job && !study.is_empty() && delivered(&status) {
            "This build was made in a study before its elements were counted, so there is nothing to plot.".into()
        } else {
            "This build has no mesh to plot.".into()
        }));
    };
    let mut out = Map::new();
    out.insert("build".into(), json!(n));
    out.extend(dict(&got).cloned().unwrap_or_default());
    Ok(Value::Object(out))
}

/// `builds._numbers`: the other builds named in `vs` (digits only, not `own`, each once, at most twelve).
fn numbers(raw: &str, own: i64) -> Vec<i64> {
    let mut out: Vec<i64> = Vec::new();
    for bit in raw.split(',') {
        let bit =
            bit.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c));
        if !bit.is_empty()
            && bit.bytes().all(|b| b.is_ascii_digit())
            && let Ok(n) = bit.parse::<i64>()
            && n != own
            && !out.contains(&n)
        {
            out.push(n);
        }
    }
    out.truncate(12);
    out
}

/// `builds._metrics_of`: build `n`'s colour-by measures, `[]` when its view cannot be read now.
async fn metrics_of(sid: uuid::Uuid, n: i64) -> Vec<Value> {
    let Ok(m) = mesh(sid, n).await else {
        return Vec::new();
    };
    let Ok(surface) = surface_of(&m).await else {
        return Vec::new();
    };
    quality_metrics_rs::port::available(Some(surface)).unwrap_or_default()
}

/// `GET .../builds/{n}/details`: what the Compare panel says about one selected mesh (application/build_details).
pub(super) async fn details(p: &Principal, sid: uuid::Uuid, n: i64, vs: &str) -> Served<Value> {
    let all = placed(sid, builds(sid).await?).await?;
    let Some(build) = all.iter().find(|b| b["number"] == json!(n)).cloned() else {
        return Err(missing(format!("This part has no build #{n}.")));
    };
    let want = numbers(vs, n);
    let others: Vec<Value> = all
        .iter()
        .filter(|b| b["number"].as_i64().is_some_and(|x| want.contains(&x)))
        .cloned()
        .collect();
    let building = text(&build, "status") == "building";
    let spreads = if building {
        None
    } else {
        spreads_for(&build).await.ok()
    };
    let metrics = if building {
        Vec::new()
    } else {
        metrics_of(sid, n).await
    };
    let read = if let Some(job) = build["job_id"].as_str().filter(|j| !j.is_empty()) {
        match uuid::Uuid::parse_str(job) {
            Ok(job) => job_status::outputs_and_result(p, job).await,
            Err(e) => Err(e.to_string()),
        }
    } else if let Some(study) = build["study_id"].as_str().filter(|s| !s.is_empty()) {
        super::study_outputs(study, n).await.map(|o| (o, None))
    } else {
        Ok((json!([]), None))
    };
    let (outputs, fr) = read.unwrap_or_else(|e| {
        eprintln!("details: the files of build #{n} were not read: {e}");
        (json!([]), None)
    });
    Ok(build_details_rs::port::details_of(
        build,
        Some(json!(others)),
        spreads,
        Some(json!(metrics)),
        Some(outputs),
        fr,
    )?)
}

/// `builds._build`: the part's build `n`, or the list's own words that there is none.
async fn listed(sid: uuid::Uuid, n: i64) -> Served<Value> {
    let found = build(sid, n).await?;
    found.ok_or_else(|| missing(super::NO_BUILD.into()))
}

/// `build_spreads`.
pub(super) async fn spreads(sid: uuid::Uuid, n: i64) -> Served<Value> {
    spreads_for(&listed(sid, n).await?).await
}

/// `build_histogram`: one measure's bars, from the view as the viewer draws them, else from the kept counts.
pub(super) async fn histogram(
    p: &Principal,
    sid: uuid::Uuid,
    n: i64,
    measure: &str,
) -> Served<Value> {
    let b = listed(sid, n).await?;
    let m = Mesh::of(&b)?;
    let job = m.as_ref().and_then(|m| m.job);
    let kept = match job {
        Some(_) => None,
        None => Some(spreads_for(&b).await?),
    };
    let data = match (job, &m) {
        (Some(job), _) => match job_status::stored_payload(p, job, &job_status::VIEWER).await? {
            Ok(data) => data,
            Err((404, _)) => json!({}),
            Err((status, words)) => {
                let status = StatusCode::from_u16(status).map_err(|e| e.to_string())?;
                return Err(Refusal::Said(status, words));
            }
        },
        (None, Some(m)) => match payload(m, Duration::ZERO).await {
            Ok(data) => data.unwrap_or_else(|| json!({})),
            Err(_) => json!({}), // not there or not readable: its kept spread answers
        },
        (None, None) => json!({}),
    };
    let surface = match dict(&data) {
        Some(d) => d.get("surface").cloned(),
        None if truthy(&data) => return Err(Refusal::Failed("the view is not a dict".into())),
        None => None,
    };
    let surface = surface.filter(truthy).unwrap_or_else(|| json!({}));
    let drawn = build_ledger_data_rs::port::histogram_of(Some(surface), measure.to_owned())?;
    if let Some(bars) = drawn {
        return Ok(bars);
    }
    let kept = match kept {
        Some(kept) => kept,
        None => spreads_for(&b).await?,
    };
    let mut all = iterate(&kept["measures"])?.into_iter();
    all.find(|m| m["measure"] == measure).ok_or_else(|| {
        let words = measure.replace('_', " ");
        missing(format!("This build has no measured spread of {words}."))
    })
}

/// A route's answer.
pub(super) fn answer(got: Served<Value>) -> Response {
    match got {
        Ok(body) => respond(StatusCode::OK, &body),
        Err(refusal) => refused(refusal),
    }
}

pub(super) fn refused(refusal: Refusal) -> Response {
    match refusal {
        Refusal::Said(status, words) => respond(status, &json!({ "detail": words })),
        Refusal::Failed(e) => python_api::server_error("build_views", e),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_chat_picture_name_is_p_and_sixteen_hex_digits() {
        assert!(
            chat_picture_name("p-0123456789abcdef") && chat_picture_name("p-0123456789abcdef\n")
        );
        assert!(
            !chat_picture_name("p-0123456789ABCDEF") && !chat_picture_name("p-0123456789abcde")
        );
        assert!(
            !chat_picture_name("p-0123456789abcdef\n\n")
                && !chat_picture_name("q-0123456789abcdef")
        );
    }

    #[test]
    fn a_picture_name_is_plain_and_short() {
        assert!(picture_name("b4-side_1") && picture_name("a\n"));
        assert!(
            !picture_name("-a") && !picture_name("A") && !picture_name("") && !picture_name("a/b")
        );
        assert!(picture_name(&"a".repeat(80)) && !picture_name(&"a".repeat(81)));
    }

    #[test]
    fn a_view_past_the_cap_is_the_services() {
        let view = |n: i64| json!({"patches": [{"face_count": n}, {"tri_count": 1}, 5]});
        let got = unthinned(&view(299_999))
            .expect("a view")
            .expect("under the cap");
        assert_eq!(got["grid"], json!({"thinned": false, "faces": 300_000}));
        assert!(unthinned(&view(300_000)).expect("a view").is_none());
    }
}
