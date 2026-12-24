//! The Rust port of `src/meshpipeline/application/change_press.py`: what an older change card's press says on a part
//! Opus owns now - the turn nobody typed that hands the card's messages to Opus, and the line the user reads.

#![forbid(unsafe_code)]

use serde_json::{Value, json};

/// `card_view.CHANGE_PRESSED_KIND`: the kind of the turn nobody typed that the press asks.
pub const CHANGE_PRESSED_KIND: &str = "change card pressed";
/// `card_view.CHANGE_PRESSED_TEXT`: the turn's text, the card's messages in place of `{said}`.
const CHANGE_PRESSED_TEXT: &str = "[Nobody typed this. The user pressed Proceed on a change card put up before this \
                                   part was yours. It held these messages they sent: {said}. Read them now. Where \
                                   they ask for a change, plan it on the mesh last delivered, set it and state the \
                                   plan: your plan is the part's card, and only its Proceed builds it - never say it \
                                   has started. One or two short sentences.]";
/// `card_view.CHANGE_TO_OPUS`: what the user reads at that press.
const CHANGE_TO_OPUS: &str =
    "Sent to Opus: {said}. Its plan for the change goes on the card; nothing has started yet.";
/// `card_view.CHANGE_NOT_ASKED`: the press refused when Opus could not be asked, even twice.
pub const CHANGE_NOT_ASKED: &str = "Opus isn't answering right now, so the change you sent was not read and nothing \
                                    has started. Press Proceed again to send it.";
/// What stands for the messages when none of them holds words the user typed.
const NO_WORDS: &str = "(no words)";

/// Port of `change_words` (`src/meshpipeline/application/change_press.py:17`): (the turn's text, the line the user
/// reads) as `{"$tuple": [text, line]}`.
pub fn change_words(notes: Value) -> Result<Value, String> {
    let said = followup_card_rs::port::quoted(notes)?;
    let said = if said.is_empty() { NO_WORDS } else { &said };
    Ok(json!({ "$tuple": [
        CHANGE_PRESSED_TEXT.replace("{said}", said),
        CHANGE_TO_OPUS.replace("{said}", said),
    ] }))
}
