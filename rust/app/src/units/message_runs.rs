//! Glue from the front door to the intake's message authority (`agents/intake/message.py`, whose pure runs are
//! `message-runs-rs`): `POST /api/v1/chat/message` (api/v1/chat.chat_message -> _chat_turn -> message.accept), written
//! in `chat_message.rs`.

use std::collections::HashMap;

use axum::extract::Request;
use axum::response::Response;

use super::projects::to_python;
use crate::auth;

#[path = "chat_message.rs"]
mod chat_message;
#[path = "chat_message_files.rs"]
mod chat_message_files;
#[path = "face_map.rs"]
pub(super) mod face_map;
#[path = "intake_turn.rs"]
pub(super) mod intake_turn;
#[path = "opus_early.rs"]
pub(super) mod opus_early;
#[path = "opus_turn.rs"]
pub(super) mod opus_turn;
#[path = "send_back.rs"]
pub(super) mod send_back;

pub async fn handle(route: &str, _params: HashMap<String, String>, req: Request) -> Response {
    if route != "POST /api/v1/chat/message" || auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    chat_message::handle(req).await
}
