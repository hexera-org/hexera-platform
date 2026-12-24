//! Glue from the front door to `run-owner-rs` (`pipeline/run_owner.py`, whose run it is): `POST
//! /api/v1/simulation/{job_id}/dispute` (api/v1/simulation.dispute_job -> send_change), written in
//! `dispute_read.rs`.

use std::collections::HashMap;

use axum::extract::Request;
use axum::response::Response;

use super::projects::to_python;
use crate::auth;

#[path = "dispute_read.rs"]
pub(in crate::units) mod dispute_read;

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if route != "POST /api/v1/simulation/{job_id}/dispute" || auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    // the `uuid.UUID` path parameter as FastAPI reads it: a refused one is judged by Python together with the body
    let Ok(params) = crate::validation::path_uuids(&params, &["job_id"]) else {
        return to_python(req).await;
    };
    let Some(job_id) = params
        .get("job_id")
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return to_python(req).await;
    };
    dispute_read::handle(job_id, req).await
}
