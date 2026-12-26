//! Glue from the front door to `parts-poll-rs` and the parts checklist's other ports: `GET
//! /api/v1/geometry/{session_id}/check/parts` (api/v1/geometry.get_check_parts), written in `parts_check.rs`.

#[path = "parts_check.rs"]
mod parts_check;

pub use parts_check::handle;
pub(in crate::units) use parts_check::view_of;
