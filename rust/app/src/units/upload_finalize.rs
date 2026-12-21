//! `POST /api/v1/upload/direct/{upload_id}/finalize` (`api/v1/upload_direct.py` `finalize_direct_upload`, `_adopt`,
//! `_replay`, `_discard`): the policy here, the bytes read by the geometry service (rust/DECISIONS.md ADR-012).
//! The name, the caller's own upload and its state, the stored object's size, then the service's
//! `upload_evidence` (the object read back and checked as `checked_upload`, `named_as_read`, `sha256_of` and
//! `_declared_unit_evidence` read it), then the adoption as one transaction under the intent's row lock, the scout
//! started by the service (`start_scout`), the greeting, and `StepFileOut`. Without a geometry service the request is
//! Python's, decided before anything is counted.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use chrono::Utc;
use serde_json::{Value, json};

use super::{MAX_FILE_BYTES, STORE_DOWN, checked_name, quota_refusal, to_python, too_large};
use crate::auth::{self, Credential, Principal};
use crate::python_api::{self, json as respond};

const NOT_FOUND: &str = "No upload with that id is waiting to be finished. Start the upload again with POST /api/v1/upload/direct.";
const EXPIRED: &str =
    "This upload was not finished in time and its file has been removed. Upload the file again.";
const NOT_ARRIVED: &str = "The file has not reached storage. Send it to the upload link first (a PUT of the whole file), then finish the upload.";
const LOOKUP_DOWN: &str = "The upload could not be looked up - finish it again in a moment.";
const NOT_RECORDED: &str = "The upload could not be recorded - finish it again in a moment. The file is kept, so it does not need to be sent again.";
/// `api/v1/upload.py` `UPLOAD_ACKNOWLEDGEMENT` (`without_tool_names` leaves it as it is).
const PART_RECEIVED: &str = "Got your part.";
const UPLOAD_ACKNOWLEDGEMENT: &str = "Got your part. Say what you need, or click faces or bodies on it and write what is to be done with them.";

/// `_Scope`: one upload as its owner names it.
pub(super) struct Scope {
    pub(super) source_id: uuid::Uuid,
    pub(super) object_key: String,
    owner_id: String,
    /// `tenant_scope.parsed_organization_id`: the organisation when it is a UUID.
    pub(super) organization: Option<uuid::Uuid>,
}

impl Scope {
    /// The upload `source_id` of the caller (`source_object_key`: `sources/<id>`).
    pub(super) fn new(source_id: uuid::Uuid, p: &Principal) -> Self {
        Self {
            source_id,
            object_key: format!("sources/{source_id}"),
            owner_id: p.owner_id.clone(),
            organization: uuid::Uuid::parse_str(&p.organization_id).ok(),
        }
    }

    /// `SourceCleanupRepository._upload_query`'s WHERE: the key, the source, the actor, and the tenant
    /// (`tenant_scope.scope`: the organisation, else the owner). Binds $1..$4.
    fn predicate(&self) -> &'static str {
        if self.organization.is_some() {
            "source_object_cleanups.object_key = $1 AND source_object_cleanups.source_id = $2 \
             AND source_object_cleanups.owner_id = $3 AND source_object_cleanups.organization_id = $4"
        } else {
            "source_object_cleanups.object_key = $1 AND source_object_cleanups.source_id = $2 \
             AND source_object_cleanups.owner_id = $3 AND source_object_cleanups.owner_id = $4"
        }
    }

    /// The intent's state under the scope (`get_upload_for_owner`, or `lock_upload_for_owner` with `FOR UPDATE`).
    async fn state(
        &self,
        conn: &mut sqlx::PgConnection,
        lock: bool,
    ) -> Result<Option<String>, sqlx::Error> {
        let sql = format!(
            "SELECT source_object_cleanups.state::text FROM source_object_cleanups WHERE {}{}",
            self.predicate(),
            if lock { " FOR UPDATE" } else { "" }
        );
        let q = sqlx::query_as::<_, (String,)>(&sql)
            .bind(&self.object_key)
            .bind(self.source_id)
            .bind(&self.owner_id);
        let q = match self.organization {
            Some(org) => q.bind(org),
            None => q.bind(self.owner_id.clone()),
        };
        Ok(q.fetch_optional(&mut *conn).await?.map(|(s,)| s))
    }
}

/// `SourceCleanupRepository.resolve`: the intent settled (no schedule kept), its detail recorded, stamped with this
/// process's clock as the repository stamps it (`datetime.now(UTC)`).
pub(super) async fn resolve(
    conn: &mut sqlx::PgConnection,
    object_key: &str,
    state: &str,
    detail: &str,
) -> Result<(), sqlx::Error> {
    sqlx::query(&format!(
        "UPDATE source_object_cleanups SET state = '{state}', updated_at = $2, next_attempt_at = NULL, \
         last_error = $3 WHERE source_object_cleanups.object_key = $1"
    ))
    .bind(object_key)
    .bind(Utc::now())
    .bind(detail.chars().take(512).collect::<String>())
    .execute(&mut *conn)
    .await?;
    Ok(())
}

/// The read-back and check of an upload of up to the size limit ran with no bound in process: the service call
/// is bounded by Cloud Run's longest request, so only a hang ends it.
const UPLOAD_EVIDENCE_WITHIN_S: u64 = 3600;

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // without a geometry service the bytes can only be read in the Python API
    if !crate::geometry::configured() {
        return to_python(req).await;
    }
    // `uuid.UUID(upload_id)` reads Unicode digits and spaces through int(): a non-ASCII id is Python's
    let Some(source_id) =
        crate::validation::stdlib_uuid(params.get("upload_id").map(String::as_str).unwrap_or(""))
    else {
        return to_python(req).await;
    };
    // `FinalizeIn` (`filename`: 1 to 1024 characters)
    let (req, v) = match crate::validation::values_for_owner(route, req, &params).await {
        Ok(checked) => checked,
        Err(answer) => return answer,
    };
    let Some(filename) = v.str("filename").map(str::to_owned) else {
        return to_python(req).await;
    };
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => {
            return python_api::server_error("upload", "unexpected credential");
        }
    };
    match finalize(&principal, &filename, source_id).await {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("upload", e),
    }
}

fn detail(status: StatusCode, text: &str) -> (StatusCode, Value) {
    (status, json!({ "detail": text }))
}

/// `finalize_direct_upload`.
async fn finalize(
    p: &Principal,
    filename: &str,
    source_id: Option<uuid::Uuid>,
) -> Result<(StatusCode, Value), String> {
    let (filename, suffix) = match checked_name(filename)? {
        Ok(named) => named,
        Err(refusal) => return Ok((StatusCode::UNPROCESSABLE_ENTITY, refusal)),
    };
    let Some(source_id) = source_id else {
        return Ok(detail(StatusCode::NOT_FOUND, NOT_FOUND));
    };
    let scope = Scope::new(source_id, p);
    let pool = crate::db::pool().ok_or("database settings unreadable")?;

    // 1. whose upload, and is it still open: someone else's id is indistinguishable from none
    let state = async {
        let mut conn = pool.acquire().await?;
        scope.state(&mut conn, false).await
    }
    .await;
    match state.as_ref().map(Option::as_deref) {
        Err(_) => return Ok(detail(StatusCode::SERVICE_UNAVAILABLE, LOOKUP_DOWN)),
        Ok(None) => return Ok(detail(StatusCode::NOT_FOUND, NOT_FOUND)),
        Ok(Some("resolved_adopted")) => return replay(pool, p, &scope, &filename).await,
        Ok(Some("pending")) => {}
        Ok(Some(_)) => return Ok(detail(StatusCode::GONE, EXPIRED)),
    }

    // 2. what arrived: its size, before a byte of it is read
    let size = match crate::storage::stat_object(&scope.object_key).await {
        Ok(size) => size,
        Err(crate::storage::ReadError::NotFound) => {
            return Ok(detail(StatusCode::CONFLICT, NOT_ARRIVED));
        }
        Err(crate::storage::ReadError::Storage) => {
            return Ok(detail(StatusCode::SERVICE_UNAVAILABLE, STORE_DOWN));
        }
    };
    if size <= 0 {
        discard(pool, &scope, "the uploaded object was empty").await;
        return Ok(detail(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Uploaded file is empty",
        ));
    }
    if size > MAX_FILE_BYTES {
        discard(pool, &scope, "the uploaded object exceeded the size limit").await;
        return Ok(detail(StatusCode::PAYLOAD_TOO_LARGE, &too_large(size)));
    }

    // 3. read it back and check it: the geometry service reads the stored bytes as the multipart upload's checks do
    let args = json!({ "object_key": scope.object_key, "suffix": suffix, "filename": filename, "size": size,
                       "source_id": source_id.to_string() });
    let read =
        crate::geometry::call_within("upload_evidence", &args, UPLOAD_EVIDENCE_WITHIN_S).await?;
    if let Some(refused) = read.get("refused") {
        let status = refused["status"]
            .as_u64()
            .and_then(|s| u16::try_from(s).ok())
            .and_then(|s| StatusCode::from_u16(s).ok())
            .ok_or("upload_evidence: a refusal without a status")?;
        // the route's `_discard` before its refusal, with the route's words for why
        if let Some(why) = refused["discard"].as_str() {
            discard(pool, &scope, why).await;
        }
        return Ok((status, json!({ "detail": refused["detail"] })));
    }
    let checked = Checked::from(&read).ok_or("upload_evidence: an unreadable answer")?;

    // 4. adopt it: the session, the source row, its interpretation and the intent's close are one transaction, taken
    // under the intent's row lock
    let (session_id, source, interpretation) = match adopt(pool, &scope, p, &checked).await {
        Ok(Adopted::Done(session_id, source, interpretation)) => {
            (session_id, source, interpretation)
        }
        // the bytes are fine and are kept: finishing again once a running job has ended needs no new upload
        Ok(Adopted::Quota(message)) => return Ok(detail(StatusCode::TOO_MANY_REQUESTS, &message)),
        Ok(Adopted::Settled(state)) => {
            return match state.as_deref() {
                Some("resolved_adopted") => replay(pool, p, &scope, &checked.filename).await,
                None => Ok(detail(StatusCode::NOT_FOUND, NOT_FOUND)),
                Some(_) => Ok(detail(StatusCode::GONE, EXPIRED)),
            };
        }
        Err(e) => {
            eprintln!("finalize_direct_upload: could not record source {source_id}: {e}");
            return Ok(detail(StatusCode::SERVICE_UNAVAILABLE, NOT_RECORDED));
        }
    };

    let greeting = scout_and_greet(
        pool,
        p,
        session_id,
        &source,
        &interpretation,
        "finalize_direct_upload",
    )
    .await;
    Ok((
        StatusCode::OK,
        json!({ "session_id": session_id.to_string(), "step_filename": checked.filename,
                "intake_greeting": greeting }),
    ))
}

/// After the source is committed: the geometry check, scouted on the worker from the moment the bytes are safe
/// (`_enqueue_geometry_check`, never raises: the upload stands whatever the queue
/// does), then the greeting stored as the session's first assistant message. The greeting said.
pub(super) async fn scout_and_greet(
    pool: &sqlx::PgPool,
    p: &Principal,
    session_id: uuid::Uuid,
    source: &Value,
    interpretation: &Value,
    route: &str,
) -> &'static str {
    let scout = json!({ "session_id": session_id.to_string(), "owner_id": p.owner_id, "source": source,
                        "interpretation": interpretation });
    if let Err(e) = crate::geometry::call("start_scout", &scout).await {
        eprintln!(
            "{route}: the geometry check could not be started - session_id={session_id}: {e}"
        );
    }
    let greeting = greeting(
        source["suffix_hint"].as_str().unwrap_or_default(),
        source["original_filename"].as_str().unwrap_or_default(),
    );
    // `SessionRepository.append_message`, its own transaction; a failure is a note, not a lost upload
    let appended = sqlx::query(
        "UPDATE chat_sessions SET messages = messages || jsonb_build_array(jsonb_build_object('role', 'assistant', \
         'content', $2::text)), updated_at = now() WHERE chat_sessions.id = $1",
    )
    .bind(session_id)
    .bind(greeting)
    .execute(pool)
    .await;
    if let Err(e) = appended {
        eprintln!("{route}: failed to persist greeting to session: {e}");
    }
    greeting
}

/// `upload.upload_greeting`: what the chat says of a new part - the short line on a file Opus owns from the upload on
/// (`engineer_chat.owns` of a session with nothing said yet, which its file alone decides), the longer one on a file no
/// Opus path reads (a whole thermal model).
fn greeting(suffix: &str, filename: &str) -> &'static str {
    // (a file that cannot be judged is Opus's)
    let opus = intake_formats_rs::port::generic_check(suffix.to_owned(), filename.to_owned());
    if opus.unwrap_or(true) {
        PART_RECEIVED
    } else {
        UPLOAD_ACKNOWLEDGEMENT
    }
}

/// What the geometry service read from the uploaded bytes.
pub(super) struct Checked {
    pub(super) suffix: String,
    pub(super) filename: String,
    digest: String,
    counted: i64,
    /// The unit the file credibly declares (`evidence.resolved and evidence.unit is not None`), and its detail.
    unit: Option<(String, String)>,
}

impl Checked {
    pub(super) fn from(v: &Value) -> Option<Self> {
        let evidence = &v["evidence"];
        let unit = match (evidence["resolved"].as_bool(), evidence["unit"].as_str()) {
            (Some(true), Some(unit)) => Some((
                unit.to_owned(),
                evidence["detail"].as_str().unwrap_or("").to_owned(),
            )),
            _ => None,
        };
        Some(Self {
            suffix: v["suffix"].as_str()?.to_owned(),
            filename: v["filename"].as_str()?.to_owned(),
            digest: v["digest"].as_str()?.to_owned(),
            counted: v["counted"].as_i64()?,
            unit,
        })
    }
}

/// `contracts/geometry_units.SCALE_TO_METRES`.
fn scale_to_metres(unit: &str) -> Option<f64> {
    match unit {
        "m" => Some(1.0),
        "mm" => Some(1e-3),
        "cm" => Some(1e-2),
        "in" => Some(0.0254),
        _ => None,
    }
}

enum Adopted {
    /// The session opened, the source payload and the interpretation payload (null without one).
    Done(uuid::Uuid, Value, Value),
    /// `_QuotaRefused`: nothing written, the intent stays pending.
    Quota(String),
    /// `_Settled`: the intent was no longer pending (or no longer there) when the lock was taken.
    Settled(Option<String>),
}

/// `_adopt`.
async fn adopt(
    pool: &sqlx::PgPool,
    scope: &Scope,
    p: &Principal,
    c: &Checked,
) -> Result<Adopted, String> {
    let e = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(e)?;
    match scope.state(&mut tx, true).await.map_err(e)? {
        Some(state) if state == "pending" => {}
        other => return Ok(Adopted::Settled(other)),
    }
    if let Some(message) = quota_refusal(&mut tx, &p.owner_id).await.map_err(e)? {
        return Ok(Adopted::Quota(message));
    }
    let session_id = create_session(&mut tx, p).await.map_err(e)?;
    let (source, interpretation) = record_source(&mut tx, scope, p, c, session_id).await?;
    tx.commit().await.map_err(e)?;
    Ok(Adopted::Done(session_id, source, interpretation))
}

/// `JobService.create_session` (`SessionRepository.create`, tenant stamped): the new session's id.
pub(super) async fn create_session(
    conn: &mut sqlx::PgConnection,
    p: &Principal,
) -> Result<uuid::Uuid, sqlx::Error> {
    let session_id = uuid::Uuid::new_v4();
    sqlx::query(
        "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted) \
         VALUES ($1, $2, $3, '[]'::jsonb, '[]'::jsonb, false)",
    )
    .bind(session_id)
    .bind(&p.owner_id)
    .bind(uuid::Uuid::parse_str(&p.organization_id).ok())
    .execute(&mut *conn)
    .await?;
    Ok(session_id)
}

/// The durable source, in the caller's transaction (the upload's source transaction, `_adopt`'s): the
/// `geometry_sources` row, the interpretation when the file credibly declares its unit, the session pointed at
/// both, and the cleanup intent closed as adopted. The source payload and the interpretation payload (null without
/// one), as the scout is handed them.
pub(super) async fn record_source(
    tx: &mut sqlx::PgConnection,
    scope: &Scope,
    p: &Principal,
    c: &Checked,
    session_id: uuid::Uuid,
) -> Result<(Value, Value), String> {
    let e = |e: sqlx::Error| e.to_string();
    // `GeometrySourceRef.__post_init__`, which `from_row` runs before anything is committed
    let hex64 = c.digest.len() == 64
        && c.digest
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
    if !hex64 || c.counted <= 0 {
        return Err("the source's digest or size is unusable".into());
    }
    sqlx::query(
        "INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, \
         sha256, size_bytes) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
    )
    .bind(scope.source_id)
    .bind(&p.owner_id)
    .bind(scope.organization)
    .bind(&c.filename)
    .bind(&c.suffix)
    .bind(&scope.object_key)
    .bind(&c.digest)
    .bind(c.counted)
    .execute(&mut *tx)
    .await
    .map_err(e)?;
    let source = json!({ "source_id": scope.source_id.to_string(), "owner_id": p.owner_id,
                         "object_key": scope.object_key, "sha256": c.digest, "size_bytes": c.counted,
                         "original_filename": c.filename, "suffix_hint": c.suffix });
    // the unit the file credibly declares, recorded with the source (`GeometryInterpretationRepository.record`)
    let (interpretation_id, interpretation) = match &c.unit {
        Some((unit, evidence)) => {
            let scale = scale_to_metres(unit).ok_or_else(|| format!("unknown unit {unit:?}"))?;
            let evidence: String = evidence.chars().take(256).collect();
            // `find`: the unique constraint's own key, owner-scoped
            let existing: Option<(uuid::Uuid, f64, String)> = sqlx::query_as(
                "SELECT id, scale_to_metres, evidence FROM geometry_interpretations WHERE owner_id = $1 \
                 AND geometry_source_id = $2 AND unit = $3 AND basis = 'file_declared'",
            )
            .bind(&p.owner_id)
            .bind(scope.source_id)
            .bind(unit)
            .fetch_optional(&mut *tx)
            .await
            .map_err(e)?;
            let (id, scale, evidence) = match existing {
                Some(row) => row,
                None => {
                    let id = uuid::Uuid::new_v4();
                    sqlx::query(
                        "INSERT INTO geometry_interpretations (id, owner_id, organization_id, geometry_source_id, \
                         unit, scale_to_metres, basis, evidence) VALUES ($1, $2, $3, $4, $5, $6, 'file_declared', $7)",
                    )
                    .bind(id)
                    .bind(&p.owner_id)
                    .bind(scope.organization)
                    .bind(scope.source_id)
                    .bind(unit)
                    .bind(scale)
                    .bind(&evidence)
                    .execute(&mut *tx)
                    .await
                    .map_err(e)?;
                    (id, scale, evidence)
                }
            };
            (
                Some(id),
                json!({ "interpretation_id": id.to_string(), "geometry_source_id": scope.source_id.to_string(),
                        "unit": unit, "scale_to_metres": scale, "basis": "file_declared", "evidence": evidence }),
            )
        }
        None => (None, Value::Null),
    };
    sqlx::query(
        "UPDATE chat_sessions SET geometry_source_id = $2, geometry_interpretation_id = $3, updated_at = now() \
         WHERE chat_sessions.id = $1",
    )
    .bind(session_id)
    .bind(scope.source_id)
    .bind(interpretation_id)
    .execute(&mut *tx)
    .await
    .map_err(e)?;
    resolve(
        tx,
        &scope.object_key,
        "resolved_adopted",
        "the geometry source row owns this object",
    )
    .await
    .map_err(e)?;
    Ok((source, interpretation))
}

/// `_replay`: a finish after the upload was already finished answers with the session the first finish opened, and
/// changes nothing.
async fn replay(
    pool: &sqlx::PgPool,
    p: &Principal,
    scope: &Scope,
    filename: &str,
) -> Result<(StatusCode, Value), String> {
    let tenant = if scope.organization.is_some() {
        "chat_sessions.organization_id = $2"
    } else {
        "chat_sessions.owner_id = $2"
    };
    let sql = format!(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.geometry_source_id = $1 AND {tenant} \
         ORDER BY chat_sessions.created_at, chat_sessions.id LIMIT 1"
    );
    let q = sqlx::query_as::<_, (uuid::Uuid,)>(&sql).bind(scope.source_id);
    let q = match scope.organization {
        Some(org) => q.bind(org),
        None => q.bind(p.owner_id.clone()),
    };
    let session = match q.fetch_optional(pool).await {
        Ok(row) => row,
        Err(_) => return Ok(detail(StatusCode::SERVICE_UNAVAILABLE, LOOKUP_DOWN)),
    };
    let Some((session_id,)) = session else {
        return Ok(detail(
            StatusCode::CONFLICT,
            "This upload was already finished.",
        ));
    };
    // `PurePath(filename).suffix`: the file name's own
    let said = greeting("", filename);
    Ok((
        StatusCode::OK,
        json!({ "session_id": session_id.to_string(), "step_filename": filename,
                "intake_greeting": said }),
    ))
}

/// `_discard`: a refused object removed, this exact key, and only while its intent is still pending (under its row
/// lock). When the database or the store cannot be reached the object is left alone: its intent stays pending and the
/// sweep settles it after the hold. Never fails the refusal the caller is about to give.
async fn discard(pool: &sqlx::PgPool, scope: &Scope, why: &str) {
    let settled = async {
        let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
        if scope
            .state(&mut tx, true)
            .await
            .map_err(|e| e.to_string())?
            .as_deref()
            != Some("pending")
        {
            return Ok(());
        }
        if let Err(e) = crate::storage::delete_object(&scope.object_key).await {
            eprintln!(
                "finalize_direct_upload: could not delete refused object {} (the intent stays pending for maintenance): {e}",
                scope.source_id
            );
            return Ok(());
        }
        resolve(&mut tx, &scope.object_key, "resolved_deleted", why)
            .await
            .map_err(|e| e.to_string())?;
        tx.commit().await.map_err(|e| e.to_string())
    }
    .await;
    if let Err(e) = settled {
        eprintln!(
            "finalize_direct_upload: could not settle refused upload {} (it stays pending for maintenance): {e}",
            scope.source_id
        );
    }
}
