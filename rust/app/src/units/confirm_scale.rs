//! Glue from the front door to `confirm-scale-rs` and the confirmation's other ports: `POST
//! /api/v1/geometry/{session_id}/check/confirm` (api/v1/geometry.confirm_check), written in `confirm_check.rs`.

#[path = "confirm_check.rs"]
mod confirm_check;
#[path = "confirm_shell.rs"]
mod confirm_shell;

pub use confirm_check::handle;
