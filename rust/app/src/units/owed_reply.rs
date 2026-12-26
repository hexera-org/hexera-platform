//! The reply owed to the user's last requirement on `GET /api/v1/geometry/{session_id}/check/parts`
//! (agents/intake/plan_reply.answer_owed), on a part no Opus path owns: the requirement's reply (`requirement_said`:
//! the plain sentence, plan_talk.reply_for, and the did-list from the checklist's facts and the "Your model" card's
//! account, reply_writer.turn_did over engines/turn_outcome - turn-outcome-rs; the count line when its cost has landed,
//! `_count_now`) or, when the checklist took nothing and the words ask, the question's answer (`_question_said`), both
//! written by `plan_reply.say`: the card with the newest words (`reply_writer.card_now`: its read made here when stale,
//! units/model_card.rs), the plan as the next run meshes it (`mesh_lookup.next_run_plan`, waited for as Python waits:
//! not at all for a requirement, up to 20 s for a question), the part's facts (`reply_writer.part_facts`), the plan
//! card and the part check as the screen shows them (`plan_card_said`: on a made plan the card intake_brief.build_brief
//! makes, units/plan_brief.rs, its engine, Checked line and the ranking's reasons; `check_state`),
//! `fea_check.planned_sizes` (units/sizes_said.rs: the check through its time box, the bodies' treatments, the kept
//! plans), `plan_now` with `cost_state`, `with_model_engine` over `reply_writer.model_plan`,
//! `agree_with_plan`, the brief and `reply_writer.write` over rust/model-inference's `call_chat_model` ("ChatReply", 25
//! s then 15 s for the whole round, the truth check's one correction, the plain sentence when the model gives nothing)
//! with the look_up_mesh tool loop (`asker_with_lookup`, at most 4 lookups: `_lookup_for` ->
//! `mesh_lookup.plan_step_look`, plan-look-rs, the point placed on the part's face map by rust/face-hits-rs;
//! `build_mesh.adelivered_ref` through the ledger's sync and, when the mesh delivered last is a study's build, its kept
//! view looked at by rust/mesh-look-rs: units/study_look.rs). Faces picked with the words are said as the plan puts
//! them (`mesh_lookup.at_plan_step`: plan-look-rs `planned_at`, nothing delivered on a part with no run) and go in the
//! brief; words that want the part's views take the look at its pictures (`with_part_seen`: units/part_look.rs, the
//! reviewer's vision call over rust/model-inference; the chat's own route takes no pictures). The reply is then kept: the session read again, the
//! one-place ask left waiting in the intake gate (`PT.waiting_ask`, `message.keep_one_place_ask`) and the message
//! appended, once - unless the conversation moved on.
//!
//! Python's, decided from reads before the request is counted (nothing asked, nothing written): the model layer not
//! installed; a plan card units/plan_brief.rs leaves to Python (a whole thermal model's job sheet, a document only
//! Python's `json.loads` reads, half of a surrogate pair); a look at the part's pictures units/part_look.rs leaves to
//! Python (a view whose key is no text, an owner's cache entry only Python reads); notes that are blank
//! (`typed_not_taken`); a sizing whose reads only Python makes (units/sizes_said.rs: a document only `json.loads`
//! reads, a sizing's parts holding NaN); a delivered study build whose view is remade on reading or holds a number no
//! finite float (units/study_look.rs); a face map rust/face-hits-rs does not take; a reply-writer step that raises (`note_id`, `asked_not_set`); a stale
//! card whose read only Python makes (model_card `read_foreseen`); and any stored document or value only Python reads.
//! Race-only: what is read after the card's read or during the model's rounds is read then (as Python does); a
//! delivered study build appearing during a lookup is said as the plan alone; a value only Python reads that appears
//! once the card's read has written is taken as the exception the read's own `except` would catch; overlapping polls: a
//! poll that finds the reply kept meanwhile is handed to Python (which owes nothing then; Python alone writes a second
//! reply and drops it), and a count line said by a poll handed over at the same time as one said here can be kept twice
//! (one Python process serialises them; several workers would not). Timing-only: the 25 s / 15 s caps, the plan's 1 s
//! polls while it is worked out.

use std::sync::OnceLock;

use model_inference::router::RoundRequest;
use serde_json::{Map, Value, json};
use turn_rs::port::{at, at_or, equal, is_mapping, py_str, text_at};
use vocabulary_rs::port::truthy;

use crate::units::message_runs::face_map;

#[path = "part_look.rs"]
mod part_look;
#[path = "study_look.rs"]
mod study_look;
use crate::units::model_card::{self, CardSession, F, Fail};
use crate::units::plan_brief::{self, BriefSession};
use crate::units::sizes_said;

type R<T> = Result<T, String>;

const PLAN_NEXT: &str = "add any mesh requirement in the chat (a size, a finer spot, a count), click faces on the part and say what they need, or press Proceed on the card to start the mesh";
const STAGE: &str = "plan, before the mesh is made";
const CARD_READING: &str = "still being read into the user's model - the 'Your model' card shows what it becomes in a moment; nothing of it is set yet";
const CARD_STALE: &str = "stale";
const RULE_CARD_SAID: &str = "CHAT-N11";
/// reply_writer.CARD_SAY: how the card's engine is to be said.
const CARD_SAY: &str = "the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what the card says it does with this part) - never another mesher, never general knowledge about one";
/// engines/fitness.RULE_WORDS: the rules that place an engine on the list, as a record names them.
const RULE_WORDS: [(&str, &str); 8] = [
    ("ENG-1", "its own turf rules this case out"),
    ("ENG-2", "the home engine for this shape"),
    ("ENG-3", "its record here clearly beats the home engine's"),
    ("ENG-4", "ranked by its measured record on shapes like this"),
    (
        "ENG-12",
        "the first pick its own declaration sets for this case",
    ),
    (
        "ENG-13",
        "the first pick for a file that is not one clean closed solid, wrapped first",
    ),
    ("ENG-16", "the first pick for flow through a CAD part"),
    (
        "ENG-17",
        "the first pick whichever way the one fact not measured yet turns out",
    ),
];
const ENGINE_NOT_CHOSEN: &str = "not chosen yet: the app picks it from the part check once the check is done and confirmed, and the plan card names it then - say that; never name an engine before the card does";
const CHECK_DRAWN: &str = "being drawn on screen: nothing is chosen or set yet";
const CHECK_FAILED: &str = "did not finish";
const CHECK_DONE: &str = "done; shown on the part panel; it goes on by itself, there is nothing for the user to press or confirm";
const CHECK_PLANNING: &str = "done and confirmed by the user; the plan is being made now";
const CHECK_PLANNED: &str = "done and confirmed by the user; the plan card is on screen";
const CONFIRMED_MARK: &str = "GEOMETRY CHECK (confirmed by the user):";
const PLAN_PENDING: &str = "the plan with the user's notes (the sizes they typed) is still being worked out, so no planned size is held for this place yet: say that plainly - it shows on the plan card in a moment, and they can ask again - and never give the part check's earlier sizes (made before their notes) as the plan, nor the size they typed as the size at this place (the plan goes finer where a hole, a curve or a thin wall needs it to build valid, so the size here is not known until it is worked out)";
const MIX_JOINED: &str = "each solid part is tied to the shells where they meet by constraint equations (CalculiX / Abaqus *EQUATION, Nastran MPC, Ansys CE) - not by shared nodes; the result counts the ties. A solid that meets no shell edge or face is not tied, and bolted or contact joins are not tied either - the result says which";
const TREATMENT_WORDS: [(&str, &str); 4] = [
    ("shell", "a shell (mid-surface, plate elements)"),
    ("solid", "a solid (tetrahedra)"),
    ("solid_hex", "a solid, hex asked"),
    ("leave_out", "left out of the mesh"),
];
const NOT_PLACED_PLAIN: &str = "That isn't placed on the part yet, so nothing is set for it. A click on the faces on the model places it.";
const ASKED_WHY: &str = "a question: nothing set by it, nothing kept";
/// reply_did: KEPT, NOT_POSSIBLE, NOTHING (the statuses that set nothing the checklist's facts add to the card's).
const KEPT: &str = "kept_for_the_run";
const NOT_POSSIBLE: &str = "not_possible";
const NOTHING: &str = "nothing_to_set";
/// plan_reply_facts.MAX_LISTED; plan_talk.WAITING (the gate's one-place ask).
const MAX_LISTED: usize = 8;
const WAITING_KEY: &str = "one_place_ask";
/// mesh_plan_reads: the notes' states.
const NOTES_CURRENT: &str = "current";
const NOTES_PENDING: &str = "pending";
const NOTES_UNREAD: &str = "unread";
const NOTES_NOT_COSTED: &str = "not_costed";
const NOTES_UNKNOWN: &str = "unknown";
/// plan_reply: the plan's cost against the notes as they stand.
const COST_CURRENT: &str = "current";
const COST_PENDING: &str = "being worked out";
const COST_NONE: &str = "could not be worked out";
/// mesh_lookup.PLAN_WAIT_S, PLAN_POLL_S, UNREAD_GRACE_S.
const PLAN_WAIT_S: f64 = 20.0;
const PLAN_POLL_S: f64 = 1.0;
const UNREAD_GRACE_S: f64 = 3.0;
/// reply_writer: the two tries' caps, the trace name, the lookups one reply may make.
const TIMEOUT_S: f64 = 25.0;
const RETRY_TIMEOUT_S: f64 = 15.0;
const MODEL_NAME: &str = "ChatReply";
const MAX_LOOKUPS: usize = 4;
/// part_matches.MATCHES, COUNT_SAID.
const MATCHES: &str = "part_matches.json";
const COUNT_SAID: &str = "part_cost_said.json";
/// agents/intake/agent_tools.LOOK_UP_MESH_TOOL, as `json.dumps` spells it.
const LOOK_UP_MESH_TOOL: &str = r#"{"type": "function", "function": {"name": "look_up_mesh", "description": "Look up the mesh at a place. After a run: what the DELIVERED mesh is there, measured - element sizes on and behind the faces, each quality measure's worst and typical value with its limit, what the plan put there, elements through the wall and round holes, the neighbouring faces; on a CFD mesh, the wall there - the surface face width, the first cell and first layer height, the layers counted, and y+ only where the run holds it. Before any run: what the PLAN for the next run puts there - the planned element size, the planned count through a wall and per quarter turn of a hole or fillet (say these as planned, never as built). Give the place as any of: faces (ids such as Face_12, Part_3_Face_2, or a body such as Part_3), body (a body's id or the name the user sees), a point in mm with a radius, a kind of place the plan made (hole, fillet, notch, wall, thin spot, band, corner), or worst_by a quality measure (scaled_jacobian, aspect_ratio, min_dihedral; after a run). With none of them it returns the thinnest walls and the tightest places. After a run, close_up: true also looks at a picture of the mesh at that place and says what it looks like there (rows, grading, how it follows the CAD's edges, anything that looks wrong) - for how the mesh looks there; it takes some seconds. Read only: it changes nothing.", "parameters": {"type": "object", "properties": {"faces": {"type": "array", "items": {"type": "string"}, "description": "Face or body ids, e.g. [\"Face_12\"] or [\"Part_3\"]."}, "body": {"type": "string", "description": "A body by its id (Part_3) or the name the user sees."}, "point_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3, "description": "A place by where it is, in mm in the delivered mesh's frame."}, "radius_mm": {"type": "number", "description": "How far round point_mm to look (default 2)."}, "kind": {"type": "string", "description": "A kind of place the plan made: hole, fillet, notch, wall, thin spot, band, corner, round, edge, area."}, "worst_by": {"type": "string", "description": "A quality measure: the worst faces by it."}, "n": {"type": "integer", "description": "How many places to return (default 3, at most 12)."}, "close_up": {"type": "boolean", "description": "After a run: also look at a close-up picture of the mesh at that place."}, "all_zones": {"type": "boolean", "description": "Before a run, with faces: also every plan zone reaching them (only when the user asks what else sizes the place; the size there is the one given)."}}, "additionalProperties": false}}}"#;

fn tool() -> Value {
    static TOOL: OnceLock<Value> = OnceLock::new();
    TOOL.get_or_init(|| serde_json::from_str(LOOK_UP_MESH_TOOL).unwrap_or_default())
        .clone()
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// A port's answer as a step's: its refusal of a value it does not carry is Python's, any other error the exception.
fn port<T>(got: R<T>) -> F<T> {
    model_card::port(got)
}

/// What only Python reads, seen after counting: the exception its `except` would catch (race-only).
fn raised(f: Fail) -> String {
    match f {
        Fail::Raised(e) | Fail::Python(e) => e,
    }
}

/// Once counted, a read whose own `except` answers `default` (what only Python reads, met after the card's read
/// wrote, taken as that exception; a Raised never reaches here: those reads catch their own).
fn soft<T>(got: F<T>, default: T) -> R<T> {
    match got {
        Ok(v) => Ok(v),
        Err(f) => {
            eprintln!(
                "plan reply: a read only Python makes, taken as its exception ({})",
                raised(f)
            );
            Ok(default)
        }
    }
}

/// `type(exc).__name__` of a port's error ("KeyError: 'x'").
fn class_of(e: &str) -> &str {
    e.split_once(": ").map_or(e, |(c, _)| c)
}

/// A dict as `{**a, key: v}` builds it on a JSON value (a value that is no dict starts empty).
fn with(v: &Value, key: &str, x: Value) -> Value {
    let mut m = match v {
        Value::Object(m) => m.clone(),
        _ => Map::new(),
    };
    m.insert(key.into(), x);
    Value::Object(m)
}

// ------------------------------------------------------------------------------------------------ the store

/// `part_matches._read(sid, name)` (and `part_seen._read_json`): the stored dict, None for anything else.
async fn dict_doc(sid: &str, name: &str) -> F<Option<Value>> {
    Ok(
        match model_card::doc(&model_card::check_key(sid, name)).await? {
            model_card::Doc::Got(v) if is_mapping(&v) => Some(v),
            _ => None,
        },
    )
}

/// `notes_plan(sid)`: the plan with the notes kept for the latest reading, {} when none (or it cannot be read).
async fn notes_plan(sid: &str) -> F<Value> {
    let got = match model_card::doc(&model_card::check_key(sid, "fea_plan_with_notes.json")).await?
    {
        model_card::Doc::Got(v) => v,
        _ => return Ok(json!({})),
    };
    let reading = dict_doc(sid, MATCHES).await?.unwrap_or_else(|| json!({}));
    Ok(mesh_plan_reads_rs::port::notes_plan_of(got, reading).unwrap_or_else(|_| json!({})))
}

/// `mesh_lookup.kept_plan(sid)`: the plan with the notes when kept, else the check's full plan; {}.
async fn kept_plan(sid: &str) -> F<Value> {
    let with_notes = notes_plan(sid).await?;
    if truthy(&with_notes) {
        return Ok(with_notes);
    }
    let kept = dict_doc(sid, "fea_plans.json")
        .await?
        .unwrap_or_else(|| json!({}));
    Ok(mesh_plan_reads_rs::port::full_plan_of(Some(kept)).unwrap_or_else(|_| json!({})))
}

/// `read_check(sid)`: None with none; Raised for a store or JSON failure.
async fn read_check(sid: &str) -> F<Option<Value>> {
    model_card::read_check(sid).await
}

// ------------------------------------------------------------------------------------------------ what is owed

/// What `answer_owed` writes from, as foreseen before counting.
#[derive(Debug, PartialEq)]
pub(super) struct Owed {
    pub(super) session: CardSession,
    /// the same row as the plan card reads it (`intake_brief.build_brief`'s columns)
    brief: BriefSession,
    /// `session.request_txt`
    request_txt: Value,
    /// `got`: the checklist as the poll answers it (`part_matches.view`), None for none
    view: Option<Value>,
    /// the requirement a reply is owed to, its id among the notes, and whether its words are a question
    note: Value,
    nid: String,
    question: bool,
    /// `list(note.get("faces") or ())`
    faces: Value,
    /// whether the words want the part's views (`reply_note.wants_views`: the look at its pictures)
    views: bool,
    /// the caller (`owner_id`: whose the model's calls are), set once counted
    pub(super) user: String,
}

use super::owed_note;

/// `PM.notes_of(session.user_notes, session.request_txt)`.
fn notes_text(o: &Owed) -> R<String> {
    py_str(&part_matches_notes_rs::port::notes_of(
        o.session.user_notes.clone(),
        o.request_txt.clone(),
    )?)
}

/// `UN.said(note)`.
fn said_of(note: &Value) -> R<String> {
    py_str(&user_notes_rs::port::said(note.clone())?)
}

/// Before counting: Ok(None) when no reply is owed (nothing done), the foresight when Rust writes it, Err when the
/// request is Python's.
pub(super) async fn foresee(
    session: &CardSession,
    request_txt: &Value,
    view: &Option<Value>,
) -> Result<Option<Owed>, String> {
    let Some(note) = owed_note(session)? else {
        return Ok(None);
    };
    if !crate::models::ready() {
        return Err("a reply owed with the model layer not installed".into());
    }
    let nid = part_matches_notes_rs::port::note_id(session.user_notes.clone(), note.clone())
        .and_then(|n| py_str(&n))
        .map_err(|e| format!("a reply owed whose note id raises ({e})"))?;
    let question =
        plan_reply_facts_rs::port::asked_not_set(note.clone(), view.clone(), nid.clone())
            .map_err(|e| format!("a reply owed whose checklist raises ({e})"))?;
    // `list(note.get("faces") or ())`: the faces picked with the words (said at the plan step: `at_plan_step`)
    let faces = Value::Array(turn_rs::port::items(&at(&note, "faces")?)?);
    let words = if question {
        text_at(&note, "text")?
    } else {
        said_of(&note)?
    };
    // words that want the part's views: the look at its pictures when none is kept (`with_part_seen`), foreseen
    let views = reply_note_rs::port::wants_views(words, Some(session.messages.clone()))?;
    // the plan card's columns, read as one row with the session the poll read (`plan_card_said(session)`)
    let id = uuid::Uuid::parse_str(&session.id).map_err(|e| e.to_string())?;
    let brief = BriefSession::read(id)
        .await?
        .ok_or("the session went between two reads")?;
    if brief.card != *session || !equal(&brief.fields["request_txt"], request_txt) {
        return Err("the session moved on between two reads".into());
    }
    let o = Owed {
        session: session.clone(),
        brief,
        request_txt: request_txt.clone(),
        view: view.clone(),
        note,
        nid,
        question,
        faces,
        views,
        user: String::new(),
    };
    if turn_rs::port::joined(&notes_text(&o)?).is_empty() {
        return Err("a reply owed over blank notes (typed_not_taken)".into());
    }
    let sid = o.session.id.clone();
    let python = |f: Fail| match f {
        Fail::Python(e) => e,
        Fail::Raised(e) => format!("foreseen as raising: {e}"),
    };
    let only = |got: F<()>| -> Result<(), String> {
        match got {
            Err(Fail::Python(e)) => Err(e),
            _ => Ok(()),
        }
    };
    // the check's sizing (`fea_check.planned_sizes`: what it reads only Python reads)
    only(sizes_said::planned_sizes(&sid).await.map(|_| ()))?;
    if views {
        part_look::foresee(&sid, None).await?;
    }
    study_look::foresee(&sid).await?;
    if matches!(face_map::kept(&sid).await?, face_map::Kept::Python) {
        return Err("a reply owed on a face map face-hits-rs does not take".into());
    }
    // the card, and its read of the newest words when it is stale
    let card = model_card::view(&o.session).await.map_err(python)?;
    if text_at(&card, "status").unwrap_or_default() == CARD_STALE {
        only(model_card::read_foreseen(&o.session).await)?;
        // the plan card read after that read wrote (`plan_card_said` -> build_brief's FEA reads: the mix names the
        // bodies): a body named with half of a surrogate pair is then a brief only Python builds
        if truthy(&o.request_txt) && plan_brief::fea_purpose(&o.brief.fields["purpose"]) {
            match model_card::facts(&sid).await {
                Ok(Some(facts)) if plan_brief::halves(&facts) => {
                    return Err(
                        "a made plan's card over bodies named with half of a surrogate pair".into(),
                    );
                }
                Err(Fail::Python(e)) => return Err(e),
                _ => {}
            }
        }
    }
    // every read the reply makes, for what only Python reads
    only(part_facts(&sid).await.map(|_| ()))?;
    only(
        check_state(&sid, &o.session.messages, false)
            .await
            .map(|_| ()),
    )?;
    only(cost_state(&o).await.map(|_| ()))?;
    only(notes_state(&o).await.map(|_| ()))?;
    only(kept_plan(&sid).await.map(|_| ()))?;
    only(turn_spec(&sid).await.map(|_| ()))?;
    only(parts_as_set(&sid).await.map(|_| ()))?;
    only(
        model_card::model_plan(&o.session, o.view.as_ref())
            .await
            .map(|_| ()),
    )?;
    only(model_card::load(&sid).await.map(|_| ()))?;
    only(count_now(&o).await.map(|_| ()))?;
    // the plan card as on screen (`plan_card_said`: intake_brief.build_brief, whose exceptions it catches)
    only(
        plan_brief::build_brief(&o.brief, None, None)
            .await
            .map(|_| ()),
    )?;
    Ok(Some(o))
}

/// Once the caller is known (`o.user`), before anything is written: Err (why) when the look at the part's pictures
/// would read the owner's cache entry only Python reads.
pub(super) async fn foresee_owner(o: &Owed) -> Result<(), String> {
    if o.views {
        part_look::foresee(&o.session.id, Some(&o.user)).await?;
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------ the reads

/// `reply_writer.part_seen_of(sid)`: `part_seen.for_chat(part_seen.load(sid))`, None for any failure.
async fn part_seen_of(sid: &str) -> F<Option<Value>> {
    let got = dict_doc(sid, "part_understanding.json").await?;
    let loaded = part_seen_chat_rs::port::loaded(got).unwrap_or_default();
    Ok(part_seen_chat_rs::port::for_chat(Some(loaded))
        .ok()
        .filter(|v| !v.is_null()))
}

/// `mesh_lookup.notes_state(sid)` with no session: from the latest reading alone.
async fn reading_pending(sid: &str, check: &Value) -> F<bool> {
    let Some(stored) = dict_doc(sid, MATCHES).await?.filter(truthy) else {
        return Ok(false); // NOTES_UNKNOWN
    };
    let state = mesh_plan_reads_rs::port::reading_state(stored.clone()).unwrap_or_default();
    if truthy(&state) {
        return Ok(state == json!(NOTES_PENDING));
    }
    let waits =
        parts_poll_rs::port::waits_of(Some(stored), Some(check.clone()), now()).unwrap_or_default();
    Ok(!waits.is_empty())
}

/// `reply_writer._check_facts(sid)`: what else the stored check measured, {} for anything it catches.
async fn check_facts(sid: &str) -> F<Value> {
    let check = match read_check(sid).await {
        Ok(Some(c)) if truthy(&c) => c,
        Ok(_) => json!({}),
        Err(Fail::Raised(_)) => return Ok(json!({})),
        Err(f) => return Err(f),
    };
    let out = part_matches_notes_rs::port::parts_seen(Some(check.clone()))
        .and_then(|seen| part_facts_rs::port::measured_facts(check.clone(), seen))
        .and_then(|so_far| check_facts_rs::port::raisers_of(check.clone(), so_far));
    let out = match port(out) {
        Ok(out) => out,
        Err(Fail::Raised(_)) => return Ok(json!({})),
        Err(f) => return Err(f),
    };
    let plan = kept_plan(sid).await?;
    let held = dict_doc(sid, MATCHES)
        .await?
        .and_then(|m| mesh_plan_reads_rs::port::held_of(m).ok())
        .filter(|h| !h.is_null());
    let Ok(mut planned) = mesh_plan_reads_rs::port::planned_thinnest_wall(Some(plan), held) else {
        return Ok(json!({}));
    };
    if truthy(&planned) && reading_pending(sid, &check).await? {
        let Ok(wall) = mesh_plan_reads_rs::port::wall_while_pending(Some(planned)) else {
            return Ok(json!({}));
        };
        planned = wall;
    }
    Ok(check_facts_rs::port::file_facts(check, out, planned).unwrap_or_else(|_| json!({})))
}

/// `reply_writer.part_facts(sid)`: Ok(Err) where it raises (`say`'s `except`: the plain sentence).
async fn part_facts(sid: &str) -> F<R<Value>> {
    let got = match model_card::facts(sid).await {
        Ok(f) => f.filter(truthy).unwrap_or_else(|| json!({})),
        Err(Fail::Raised(_)) => {
            let seen = part_seen_of(sid).await?;
            return Ok(Ok(seen.map_or_else(|| json!({}), |s| json!({ "seen": s }))));
        }
        Err(f) => return Err(f),
    };
    let extra = check_facts(sid).await?;
    let bodies = match port(part_facts_rs::port::fact_bodies(got.clone())) {
        Ok(b) => b,
        Err(Fail::Raised(e)) => return Ok(Err(e)),
        Err(f) => return Err(f),
    };
    let seen = part_seen_of(sid).await?;
    match port(part_facts_rs::port::part_facts_from(
        got, bodies, extra, seen,
    )) {
        Ok(f) => Ok(Ok(f)),
        Err(Fail::Raised(e)) => Ok(Err(e)),
        Err(f) => Err(f),
    }
}

/// `reply_writer.check_confirmed(sid, messages)`: the stored confirmation, else its declaration in the conversation.
async fn check_confirmed(sid: &str, messages: &[Value]) -> bool {
    let declared = messages.iter().any(|m| {
        is_mapping(m)
            && at(m, "role").is_ok_and(|r| equal(&r, &json!("assistant")))
            && text_at(m, "content").is_ok_and(|c| c.starts_with(CONFIRMED_MARK))
    });
    declared
        || crate::storage::read_object(&model_card::check_key(sid, "confirmed.json"))
            .await
            .is_ok()
}

/// `reply_writer.check_state(sid, messages, planned=...)`: the part check as it stands; Raised where it raises.
async fn check_state(sid: &str, messages: &Value, planned: bool) -> F<Value> {
    let check = match read_check(sid).await {
        Ok(Some(c)) => c,
        Ok(None) | Err(Fail::Raised(_)) => return Ok(json!({})),
        Err(f) => return Err(f),
    };
    if !is_mapping(&check) {
        return Ok(json!({}));
    }
    let messages = port(turn_rs::port::items(messages))?;
    let status = port(text_at(&check, "status"))?;
    let confirmed = check_confirmed(sid, &messages).await;
    let state = if confirmed {
        if planned {
            CHECK_PLANNED
        } else {
            CHECK_PLANNING
        }
    } else if matches!(status.as_str(), "pending" | "scouted") {
        CHECK_DRAWN
    } else if status == "failed" {
        CHECK_FAILED
    } else {
        CHECK_DONE
    };
    let mut out = Map::new();
    out.insert("rule".into(), json!(RULE_CARD_SAID));
    out.insert("state".into(), json!(state));
    let progress = port(at(&check, "progress"))?;
    let took = if is_mapping(&progress) {
        port(at(&progress, "current"))?
    } else {
        json!("")
    };
    if (confirmed || !matches!(status.as_str(), "pending" | "scouted" | "failed"))
        && took.as_str().is_some_and(|t| t.starts_with("Checked"))
    {
        out.insert("took".into(), took);
    }
    if confirmed {
        let last = messages
            .iter()
            .filter(|m| is_mapping(m))
            .rev()
            .find(|m| at(m, "role").is_ok_and(|r| equal(&r, &json!("assistant"))));
        let words = match last {
            Some(m) => port(text_at(m, "content"))?,
            None => String::new(),
        };
        if !words.is_empty()
            && !port(user_notes_rs::port::system_written(json!(words)))?
            && (words.contains('?')
                || display_names_rs::port::lower(&words).contains("tell me what to change")
                || port(flow_rs::port::is_conditions_question(json!(words)))?)
        {
            out.insert(
                "the_app_asked".into(),
                json!(words.chars().take(400).collect::<String>()),
            );
        }
    }
    Ok(Value::Object(out))
}

/// `plan_reply.cost_state(session, view)`: whether the plan cost on the view is the cost of the notes as they stand.
async fn cost_state(o: &Owed) -> F<&'static str> {
    let got: F<&'static str> = async {
        let notes = port(notes_text(o))?;
        if turn_rs::port::joined(&notes).is_empty() {
            return Ok(COST_CURRENT);
        }
        let check = read_check(&o.session.id).await?;
        let seen = port(part_matches_notes_rs::port::parts_seen(check.clone()))?
            .filter(truthy)
            .unwrap_or_else(|| json!({"route": "cfd", "table": []}));
        let stored = dict_doc(&o.session.id, MATCHES).await?;
        let Some(stored) = stored.filter(truthy) else {
            return Ok(COST_PENDING);
        };
        let table = port(fea_check_rs::port::py::subscript(&seen, "table"))?;
        let key = port(part_matches_notes_rs::port::key_of(json!(notes), table))?;
        if !equal(&port(at(&stored, "status"))?, &json!("done"))
            || !equal(&port(at(&stored, "key"))?, &key)
        {
            return Ok(COST_PENDING);
        }
        if !truthy(&port(at(&stored, "cost"))?) {
            let waits = parts_poll_rs::port::waits_of(Some(stored.clone()), check, now())
                .unwrap_or_default();
            let pending = truthy(&port(at(&stored, "cost_pending"))?) || !waits.is_empty();
            return Ok(if pending { COST_PENDING } else { COST_NONE });
        }
        let view = o.view.clone().unwrap_or_default();
        let cost = port(at_or(&view, "cost"))?;
        if is_mapping(&cost) {
            let was = port(reply_did_rs::port::own_dict(&port(
                fea_check_rs::port::py::subscript(&stored, "cost"),
            )?))?;
            let now_ = port(reply_did_rs::port::own_dict(&cost))?;
            if !equal(&Value::Object(was), &Value::Object(now_)) {
                return Ok(COST_PENDING);
            }
        }
        Ok(COST_CURRENT)
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!(
                "plan reply: the plan's cost not matched to the notes ({})",
                class_of(&e)
            );
            Ok(COST_PENDING)
        }
        got => got,
    }
}

/// `mesh_lookup.notes_state(sid, session)` with notes that are not blank (foreseen).
async fn notes_state(o: &Owed) -> F<&'static str> {
    let got: F<&'static str> = async {
        let stored = dict_doc(&o.session.id, MATCHES)
            .await?
            .unwrap_or_else(|| json!({}));
        let notes = port(notes_text(o))?;
        let check = read_check(&o.session.id).await?;
        let seen = port(part_matches_notes_rs::port::parts_seen(check.clone()))?
            .filter(truthy)
            .unwrap_or_else(|| json!({"route": "cfd", "table": []}));
        let table = port(fea_check_rs::port::py::subscript(&seen, "table"))?;
        let key = port(part_matches_notes_rs::port::key_of(json!(notes), table))?;
        if !equal(&port(at(&stored, "key"))?, &key) {
            return Ok(NOTES_UNREAD);
        }
        let state = port(mesh_plan_reads_rs::port::reading_state(stored.clone()))?;
        if let Some(s) = state.as_str().filter(|s| !s.is_empty()) {
            return Ok(match s {
                NOTES_CURRENT => NOTES_CURRENT,
                NOTES_PENDING => NOTES_PENDING,
                NOTES_NOT_COSTED => NOTES_NOT_COSTED,
                NOTES_UNREAD => NOTES_UNREAD,
                _ => NOTES_UNKNOWN,
            });
        }
        let waits = parts_poll_rs::port::waits_of(Some(stored), check, now()).unwrap_or_default();
        Ok(if waits.is_empty() {
            NOTES_NOT_COSTED
        } else {
            NOTES_PENDING
        })
    }
    .await;
    match got {
        Err(Fail::Raised(_)) => Ok(NOTES_UNKNOWN),
        got => got,
    }
}

/// `mesh_lookup.next_run_plan(sid, session=session, wait_s=...)`: the plan as the next run will mesh it, waited for
/// while the notes are read or costed, then {"pending": state}.
async fn next_run_plan(o: &Owed, wait_s: Option<f64>) -> F<Value> {
    let wait = wait_s.unwrap_or(PLAN_WAIT_S);
    let t0 = std::time::Instant::now();
    let mut under_way = false;
    loop {
        let state = notes_state(o).await?;
        under_way = under_way || state == NOTES_PENDING;
        if state == NOTES_NOT_COSTED || state == NOTES_UNKNOWN {
            return kept_plan(&o.session.id).await;
        }
        if state == NOTES_CURRENT {
            let plan = notes_plan(&o.session.id).await?;
            return if truthy(&plan) {
                Ok(plan)
            } else {
                kept_plan(&o.session.id).await
            };
        }
        let bound = if under_way {
            wait
        } else {
            wait.min(UNREAD_GRACE_S)
        };
        if t0.elapsed().as_secs_f64() >= bound {
            return Ok(json!({ "pending": state }));
        }
        tokio::time::sleep(std::time::Duration::from_secs_f64(PLAN_POLL_S)).await;
    }
}

/// `reply_writer.reader_question(sid)`: the model reader's open question, kept with its reading.
async fn reader_question(sid: &str) -> F<String> {
    let got = model_card::load(sid).await?;
    let read = at_or(&got, "read");
    let q = match read.and_then(|r| at_or(&r, "question")) {
        Ok(q) => q,
        Err(_) => return Ok(String::new()),
    };
    let q = turn_rs::port::str_or_empty(&q).unwrap_or_default();
    Ok(turn_rs::port::joined(&q).chars().take(300).collect())
}

/// `reply_writer.turn_spec(sid)`: the model spec with its card rows, None when there is none yet (or it raises).
async fn turn_spec(sid: &str) -> F<Option<Value>> {
    let facts = match model_card::facts(sid).await {
        Ok(Some(f)) => f,
        Ok(None) | Err(Fail::Raised(_)) => return Ok(None),
        Err(f) => return Err(f),
    };
    let record = model_card::load(sid).await?;
    match port(model_spec_view_rs::port::spec_of(record, Some(facts))) {
        Ok(spec) => Ok(Some(spec)),
        Err(Fail::Raised(_)) => Ok(None),
        Err(f) => Err(f),
    }
}

/// `reply_writer.turn_did(note, sid)`: what one message really set by the card's account; [] when it raises.
async fn turn_did(note: &Value, sid: &str) -> F<Vec<Value>> {
    let spec = turn_spec(sid).await?;
    let got = turn_outcome_rs::port::turn_outcome(Some(note.clone()), spec)
        .and_then(|entries| reply_did_rs::port::did_from_turn(json!(entries)));
    match port(got) {
        Ok(did) => Ok(did),
        Err(Fail::Raised(e)) => {
            eprintln!("chat reply: no turn outcome ({})", class_of(&e));
            Ok(Vec::new())
        }
        Err(f) => Err(f),
    }
}

/// `reply_writer.parts_as_set(sid)`: each part's treatment as the user's model sets it for the run; None when none.
async fn parts_as_set(sid: &str) -> F<Option<Value>> {
    let got: F<Option<Value>> = async {
        // `model_spec.for_run(sid)` (its own `except`: None)
        let record = model_card::load(sid).await?;
        if !truthy(&record) {
            return Ok(None);
        }
        let spec = async {
            let facts = model_card::facts(sid).await?;
            let spec = port(model_spec_view_rs::port::spec_of(record.clone(), facts))?;
            if equal(&port(at(&record, "route"))?, &json!("flow")) {
                return port(model_spec_view_rs::port::for_flow_run(Some(spec)));
            }
            Ok(
                if port(spec_card_rs::port::said_anything(Some(spec.clone())))? {
                    Some(spec)
                } else {
                    None
                },
            )
        }
        .await;
        let spec = match spec {
            Ok(s) => s,
            Err(Fail::Raised(_)) => None,
            Err(f) => return Err(f),
        };
        let said = port(spec_file_rs::port::treatments(spec.clone()))?;
        let said = turn_rs::port::dicts::items_of(&said).unwrap_or_default();
        if said.is_empty() {
            return Ok(None);
        }
        let facts = model_card::facts(sid)
            .await?
            .filter(truthy)
            .unwrap_or_else(|| json!({}));
        let mut names: Vec<(String, String)> = Vec::new();
        for b in port(turn_rs::port::items(&port(at(&facts, "bodies"))?))? {
            if !is_mapping(&b) {
                continue;
            }
            let (id, name) = (
                port(py_str(&port(at(&b, "id"))?))?,
                port(text_at(&b, "name"))?,
            );
            match names.iter_mut().find(|(k, _)| *k == id) {
                Some(slot) => slot.1 = name,
                None => names.push((id, name)),
            }
        }
        let named = |bid: &str| {
            names
                .iter()
                .find(|(k, _)| k == bid)
                .map(|(_, n)| n.clone())
                .unwrap_or_default()
        };
        let mut rows = Vec::new();
        let mut kinds = Vec::new();
        for (bid, kind) in &said {
            let (bid, kind) = (port(py_str(bid))?, port(py_str(kind))?);
            let part = Some(named(&bid))
                .filter(|n| !n.is_empty())
                .unwrap_or_else(|| bid.clone());
            let words = TREATMENT_WORDS
                .iter()
                .find(|(k, _)| *k == kind)
                .map_or(kind.as_str(), |(_, w)| w);
            rows.push(json!({"part": part, "meshed_as": words}));
            kinds.push(kind);
        }
        let said_ids: Vec<String> = said
            .iter()
            .filter_map(|(k, _)| k.as_str().map(str::to_owned))
            .collect();
        let others: Vec<String> = names
            .iter()
            .filter(|(bid, _)| !said_ids.contains(bid))
            .map(|(bid, n)| if n.is_empty() { bid.clone() } else { n.clone() })
            .collect();
        let mut out = Map::new();
        out.insert(
            "each_part".into(),
            json!(rows.into_iter().take(24).collect::<Vec<_>>()),
        );
        out.insert(
            "from".into(),
            json!("the user's model for the run (the 'Your model' card, with their edits)"),
        );
        if !others.is_empty() {
            out.insert(
                "parts_with_none_said".into(),
                json!(others.into_iter().take(24).collect::<Vec<_>>()),
            );
        }
        let joins = port(at_or(&spec.clone().unwrap_or_default(), "connections"))?;
        if truthy(&joins) {
            let joins = match joins {
                Value::Array(a) => Value::Array(a.into_iter().take(12).collect()),
                other => other,
            };
            out.insert("joins".into(), joins);
        }
        let shellish = kinds.iter().any(|k| k == "shell");
        let solidish = kinds.iter().any(|k| k == "solid" || k == "solid_hex");
        if shellish && solidish {
            out.insert("how_parts_are_joined".into(), json!(MIX_JOINED));
        }
        Ok(Some(Value::Object(out)))
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!(
                "chat reply: the parts' treatments were not read ({})",
                class_of(&e)
            );
            Ok(None)
        }
        got => got,
    }
}

/// `reply_writer.part_names(sid)`: each body's id and the name the user sees; {} when there are none.
async fn part_names(sid: &str) -> F<Value> {
    match model_card::facts(sid).await {
        Ok(f) => Ok(
            reply_reads_rs::port::names_of(f.filter(truthy).unwrap_or_else(|| json!({})))
                .unwrap_or_else(|_| json!({})),
        ),
        Err(Fail::Raised(_)) => Ok(json!({})),
        Err(f) => Err(f),
    }
}

/// `plan_reply._count_now(session, view, note, note_id)`: the count line for this requirement when its cost has
/// already landed, and its key; ("", Null) otherwise (it never raises).
async fn count_now(o: &Owed) -> F<(String, Value)> {
    let got: F<(String, Value)> = async {
        let sid = &o.session.id;
        let check = read_check(sid).await?;
        let seen = port(part_matches_notes_rs::port::parts_seen(check))?;
        let stored = dict_doc(sid, MATCHES).await?;
        let notes = part_matches_notes_rs::port::notes_of(
            o.session.user_notes.clone(),
            o.request_txt.clone(),
        );
        // (the notes are read only once the reading is done and costed; one that raises then owes nothing either)
        let got = match notes {
            Ok(notes) => port(parts_poll_rs::port::cost_owed(seen, stored, notes))?,
            Err(_) => None,
        };
        let Some(got) = got else {
            return Ok((String::new(), Value::Null));
        };
        let said = dict_doc(sid, COUNT_SAID)
            .await?
            .unwrap_or_else(|| json!({}));
        if equal(
            &port(at(&said, "key"))?,
            &port(fea_check_rs::port::py::subscript(&got, "key"))?,
        ) {
            return Ok((String::new(), Value::Null));
        }
        let Some(view) = o.view.clone().filter(truthy) else {
            return Ok((String::new(), Value::Null));
        };
        if !equal(&port(at(&view, "cost"))?, &port(at(&got, "cost"))?) {
            return Ok((String::new(), Value::Null));
        }
        let mine = port(plan_talk_rs::port::mine(
            o.note.clone(),
            Some(view.clone()),
            o.nid.clone(),
        ))?;
        let rows = match turn_rs::port::dicts::marker(&mine) {
            Some(("$tuple", Value::Array(p))) => p.first().cloned().unwrap_or_default(),
            _ => Value::Null,
        };
        let Some(cost) =
            port(plan_talk_rs::port::cost_mine(Some(view), rows.clone()))?.filter(truthy)
        else {
            return Ok((String::new(), Value::Null));
        };
        let mut typed = String::new();
        for r in port(turn_rs::port::items(&rows))? {
            let count = port(at(&r, "count"))?;
            if truthy(&count) {
                typed = port(text_at(&count, "typed"))?;
                break;
            }
        }
        let line = port(plan_talk_rs::port::cost_line(cost, typed))?;
        let key = port(at(&got, "key"))?;
        Ok((line, json!(port(turn_rs::port::str_or_empty(&key))?)))
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("plan reply: no count for the reply ({})", class_of(&e));
            Ok((String::new(), Value::Null))
        }
        got => got,
    }
}

// ------------------------------------------------------------------------------------------------ the reply

/// What `plan_reply.say` and `reply_writer.write` give back: the words, and whether the model wrote them.
struct Said {
    text: String,
    by_model: bool,
}

/// `say`'s arguments past `session`.
struct Asked {
    words: String,
    did: Vec<Value>,
    plain: String,
    where_: &'static str,
    /// `faces`: the faces picked with the words
    faces: Value,
    pictures: i64,
    plan: Option<Value>,
    facts: Option<Value>,
    card: Option<Value>,
}

/// After counting: `answer_owed`'s body - the reply written, then kept unless the conversation moved on. The reply as
/// kept ("" when nothing was kept).
pub(super) async fn answer(o: &Owed, p: &crate::auth::Principal) -> String {
    let got: R<String> = async {
        let (reply, source) = if o.question {
            let text = port(text_at(&o.note, "text")).map_err(raised)?;
            question_said(o, &text).await?
        } else {
            requirement_said(o).await?
        };
        let kept = keep(o, p, &reply).await?;
        if kept {
            eprintln!(
                "plan reply: said (NOTE-19, source={source}) - session={}",
                o.session.id
            );
            Ok(reply)
        } else {
            Ok(String::new())
        }
    }
    .await;
    got.unwrap_or_else(|e| {
        let text: String = e.chars().take(200).collect();
        eprintln!("plan reply: not said ({text}) - session={}", o.session.id);
        String::new()
    })
}

/// `_question_said(session, text, view, plan, ...)`: a question at the plan step, answered by the reply writer.
async fn question_said(o: &Owed, text: &str) -> R<(String, &'static str)> {
    // (`fea_check.planned_sizes(sid)`, foreseen as Rust's: one only Python reads since is the reply not said - race-only)
    let plan = sizes_said::planned_sizes(&o.session.id)
        .await
        .map_err(raised)?;
    let pictures = plan_talk_rs::port::pictures_of(o.note.clone())?.len() as i64;
    let asks = reply_did_rs::port::their_asks(o.view.clone())?;
    let f = plan_reply_facts_rs::port::question_facts(
        text.to_owned(),
        asks,
        Some(plan.clone()),
        Some(o.faces.clone()),
        pictures,
    )?;
    let did = reply_did_rs::port::item(
        text.to_owned(),
        NOTHING.into(),
        String::new(),
        ASKED_WHY.into(),
        String::new(),
    )?;
    let mut facts = Map::new();
    for k in [
        "your_requirements",
        "waiting_for_a_click",
        "still_being_read",
        "not_known_yet",
    ] {
        let v = at(&f, k)?;
        if truthy(&v) {
            facts.insert(k.into(), v);
        }
    }
    let plain = plan_reply_facts_rs::port::answer_plain(f)?;
    let asked = Asked {
        words: text.to_owned(),
        did: vec![did],
        plain,
        where_: "plan_question",
        faces: o.faces.clone(),
        pictures,
        plan: Some(plan),
        facts: (!facts.is_empty()).then(|| json!({ "requirements_so_far": facts })),
        card: None,
    };
    Ok(say(o, asked).await)
}

/// `requirement_said(session, note, view, note_id=..., owner_id=...)`: a requirement's reply.
async fn requirement_said(o: &Owed) -> R<(String, &'static str)> {
    let note = &o.note;
    let view = o.view.clone();
    let mut plain = plan_talk_rs::port::reply_for(note.clone(), view.clone(), o.nid.clone())?;
    let said = said_of(note)?;
    let fixed = plan_talk_rs::port::fixed_reply(note.clone(), view.clone())?;
    let sets = |did: &[Value]| -> R<(bool, bool)> {
        let (mut any, mut all) = (false, true);
        for i in did {
            let s = reply_did_rs::port::sets(i)?;
            any |= s;
            all &= s;
        }
        Ok((any, all))
    };
    let mut card = None;
    let did = if !fixed.is_empty() {
        vec![reply_did_rs::port::item(
            said.clone(),
            KEPT.into(),
            String::new(),
            fixed.clone(),
            String::new(),
        )?]
    } else {
        let facts = plan_reply_facts_rs::port::facts(note.clone(), view.clone(), o.nid.clone())?;
        let mut did = reply_did_rs::port::did_from_plan_facts(facts)?;
        let turn = turn_did(note, &o.session.id).await.map_err(raised)?;
        if !turn.is_empty() {
            let mut kept = turn.clone();
            for i in did {
                let status = at(&i, "status")?;
                if [KEPT, NOT_POSSIBLE, NOTHING]
                    .iter()
                    .any(|s| equal(&status, &json!(s)))
                {
                    kept.push(i);
                }
            }
            did = kept;
        }
        let now_card = model_card::card_now(&o.session, None)
            .await
            .map_err(raised)?;
        let by_card =
            reply_did_rs::port::did_by_card(json!(did), Some(now_card.clone()), said.clone())?;
        if by_card != did {
            did = by_card;
            let p = reply_did_rs::port::plain_of(json!(did))?;
            if !p.is_empty() {
                plain = p;
            }
        }
        let (any, all) = sets(&did)?;
        if !turn.is_empty() && !all {
            let p = reply_did_rs::port::plain_of(json!(did))?;
            if !p.is_empty() {
                plain = p;
            }
        }
        if !all && !any && plain.contains("Done: ") {
            plain = NOT_PLACED_PLAIN.into();
        }
        card = Some(now_card);
        did
    };
    let (mut count_line, count_key) = count_now(o).await.map_err(raised)?;
    if !count_line.is_empty() && !sets(&did)?.0 {
        count_line.clear();
    }
    if !count_line.is_empty() {
        let not_the_plan = match model_card::costing_not_the_plan(&o.session, o.view.as_ref()).await
        {
            Ok(n) => n,
            Err(f) => {
                eprintln!(
                    "plan reply: the model's plan not read for the count line ({})",
                    raised(f)
                );
                true
            }
        };
        if not_the_plan {
            count_line.clear();
        }
    }
    if !count_line.is_empty() {
        plain = format!("{plain} {count_line}");
    }
    let mut before = Vec::new();
    let asks = reply_did_rs::port::their_asks(view.clone())?
        .filter(truthy)
        .unwrap_or_else(|| json!({}));
    for r in turn_rs::port::items(&at(&asks, "rows")?)? {
        if !is_mapping(&r) || text_at(&r, "note")? == o.nid {
            continue;
        }
        let place = plan_talk_rs::port::row_place(r.clone())?;
        let place = match turn_rs::port::dicts::marker(&place) {
            Some(("$tuple", Value::Array(p))) => p.first().cloned().unwrap_or_default(),
            _ => place.get(0).cloned().unwrap_or_default(),
        };
        before.push(json!({"what": plan_talk_rs::port::row_what(r)?, "where": place}));
    }
    before.truncate(MAX_LISTED);
    let mut facts = Map::new();
    if !count_line.is_empty() {
        facts.insert("element_count_now".into(), json!(count_line));
    }
    facts.insert("already_set_before".into(), Value::Array(before));
    let pictures = plan_talk_rs::port::pictures_of(note.clone())?.len() as i64;
    let asked = Asked {
        words: said,
        did,
        plain,
        where_: "plan_requirement",
        faces: o.faces.clone(),
        pictures,
        plan: None,
        facts: Some(Value::Object(facts)),
        card: if fixed.is_empty() { card } else { None },
    };
    let got = say(o, asked).await;
    if !count_key.is_null() && truthy(&count_key) {
        let mark = json!({"key": count_key, "at": now()});
        let written = crate::stored_json::dumps(&crate::stored_json::from_port(mark));
        let object = model_card::check_key(&o.session.id, COUNT_SAID);
        if let Err(e) =
            crate::storage::put_bytes(&object, written.into_bytes(), "application/octet-stream")
                .await
        {
            return Err(format!("the count said not kept ({e})"));
        }
    }
    Ok(got)
}

/// `plan_reply.say(...)`: the reply written from the conversation, the part's facts, the plan and what this message
/// did; the plain sentence when any step raises. Never raises: (text, source).
async fn say(o: &Owed, a: Asked) -> (String, &'static str) {
    let plain = a.plain.clone();
    match said(o, a).await {
        Ok(s) => (s.text, if s.by_model { "model" } else { "fallback" }),
        Err(e) => {
            let text: String = e.chars().take(200).collect();
            eprintln!(
                "plan reply: the reply writer failed ({text}) - session={}",
                o.session.id
            );
            (plain, "fallback")
        }
    }
}

/// `say` past its `try`.
async fn said(o: &Owed, a: Asked) -> R<Said> {
    let sid = o.session.id.clone();
    let card = match a.card {
        Some(c) => c,
        None => model_card::card_now(&o.session, None)
            .await
            .map_err(raised)?,
    };
    let wait = if a.where_ == "plan_requirement" {
        Some(0.0)
    } else {
        None
    };
    let next_plan = next_run_plan(o, wait).await.map_err(raised)?;
    let mut part = part_facts(&sid).await.map_err(raised)??;
    // the plan card as on screen and its engine (`plan_card_said`)
    let shown = plan_card_said(o).await?;
    let mut facts = match a.facts.clone() {
        Some(f) if truthy(&f) => Value::Object(reply_did_rs::port::own_dict(&f)?),
        _ => json!({}),
    };
    facts = with(&facts, "the_plan_card_on_screen", shown.clone());
    let planned_flag = truthy(&o.request_txt);
    let state = soft(
        check_state(&sid, &o.session.messages, planned_flag).await,
        json!({}),
    )?;
    if truthy(&state) {
        facts = with(&facts, "the_part_check", state);
    }
    part = reply_plan_rs::port::with_card_engine(Some(part), Some(shown))?;
    let pending = truthy(&at(&next_plan, "pending")?);
    let wall = at(&part, "thinnest_wall")?;
    if pending && truthy(&wall) {
        part = with(
            &part,
            "thinnest_wall",
            mesh_plan_reads_rs::port::wall_while_pending(Some(wall))?,
        );
    }
    if text_at(&card, "status")? == CARD_STALE {
        part = with(&part, "each_part_pending", json!(CARD_READING));
    }
    if truthy(&a.faces) {
        // `mesh_lookup.at_plan_step(sid, faces, rows_of_card(card), job_id="", plan=next_plan)`
        let rows = reply_did_rs::port::rows_of_card(Some(card.clone()))?;
        let here = at_plan_step(&a.faces, &rows, &next_plan)?;
        if truthy(&here) {
            facts = with(&facts, "at_the_faces_they_picked", here);
        }
    }
    let plan = match a.plan.clone() {
        Some(plan) => plan,
        // (`if plan is None and sid: plan = fea_check.planned_sizes(sid)`, foreseen as Rust's)
        None => sizes_said::planned_sizes(&sid).await.map_err(raised)?,
    };
    let mut any_sets = false;
    for i in &a.did {
        any_sets |= reply_did_rs::port::sets(i)?;
    }
    let cost = soft(cost_state(o).await, COST_PENDING)?;
    let mut planned =
        reply_plan_rs::port::plan_now(o.view.clone(), Some(plan), any_sets, cost.to_owned())?;
    let model = soft(
        model_card::model_plan(&o.session, o.view.as_ref()).await,
        json!({}),
    )?;
    planned = reply_plan_rs::port::with_model_engine(Some(planned), Some(model))?;
    if pending && a.where_ != "plan_requirement" {
        let mut kept = Map::new();
        for k in ["engine", "element"] {
            let v = at(&planned, k)?;
            if is_mapping(&planned) && truthy(&v) {
                kept.insert(k.into(), v);
            }
        }
        kept.insert("sizes_with_their_notes".into(), json!(PLAN_PENDING));
        planned = Value::Object(kept);
    }
    let did = reply_did_rs::port::agree_with_plan(json!(a.did), Some(planned.clone()))?;
    let conversation = Value::Array(turn_rs::port::items(&o.session.messages)?);
    let route = match flow_rs::port::route_of(conversation) {
        Ok(r) if r == "fea" => "FEA (structural)",
        Ok(r) if r == "cfd" => "CFD (flow)",
        _ => "",
    };
    let open = soft(reader_question(&sid).await, String::new())?;
    let b = reply_note_rs::port::brief(
        a.words.clone(),
        STAGE.into(),
        Some(json!(did)),
        Some(a.faces.clone()),
        a.pictures,
        route.into(),
        Some(part),
        Some(planned),
        Some(facts),
        PLAN_NEXT.into(),
        open,
        a.plain.clone(),
    )?;
    write(o, b, &a.plain, &card).await
}

/// `mesh_lookup.at_plan_step(sid, picks, rows, job_id="", plan=plan)`: what the plan for the next run puts at the faces
/// picked (the reply owed is on a part with no run: nothing delivered is looked up); {} with no pick.
fn at_plan_step(picks: &Value, rows: &[Value], plan: &Value) -> R<Value> {
    if plan_look_rs::port::pick_ids(Some(picks.clone()))?.is_empty() {
        return Ok(json!({}));
    }
    let planned = if is_mapping(plan) && truthy(&at(plan, "pending")?) {
        let picked = plan_look_rs::port::picked_named(Some(picks.clone()))?;
        json!({"not_held": PLAN_PENDING, "picked": picked})
    } else if truthy(plan) {
        let rows = Some(json!(rows));
        plan_look_rs::port::planned_at(Some(plan.clone()), Some(picks.clone()), rows, false)?
    } else {
        json!({})
    };
    let mut out = Map::new();
    if truthy(&planned) {
        out.insert("planned_for_the_next_run".into(), planned);
    }
    Ok(Value::Object(out))
}

/// `reply_writer.plan_card_said(session)`: the plan card as it is on screen - its engine, the card's Checked line for
/// it, the ranking's reasons, its input and purpose - from the card's own builder; the engine said as not chosen when
/// the card names none. Err where `ranking_reasons` raises (outside the `try`: `say`'s `except`).
async fn plan_card_said(o: &Owed) -> R<Value> {
    let card = match plan_brief::build_brief(&o.brief, None, None).await {
        Ok(Some(card)) if truthy(&card) => card,
        Ok(_) => json!({}),
        Err(Fail::Raised(e)) => {
            eprintln!("chat reply: the plan card was not read ({})", class_of(&e));
            json!({})
        }
        // (foreseen as Rust's, a body named with half of a surrogate pair included: a value only Python reads that
        // appears once the card's read has written - the model's own reading holding one - is taken as the exception
        // the read's own `except` would catch)
        Err(Fail::Python(e)) => {
            eprintln!("plan reply: a read only Python makes, taken as its exception ({e})");
            json!({})
        }
    };
    card_said(&card, &o.brief.card.intake_gate)
}

/// `plan_card_said` past its `try`: what the card says, over the session's intake gate (`ranking_reasons`).
fn card_said(card: &Value, gate: &Value) -> R<Value> {
    let engine = at(card, "engine")?;
    let label = at(card, "engine_label")?;
    if !truthy(&engine) || !truthy(&label) {
        return Ok(json!({"rule": RULE_CARD_SAID, "engine": ENGINE_NOT_CHOSEN}));
    }
    let mut out = Map::new();
    out.insert("rule".into(), json!(RULE_CARD_SAID));
    out.insert("engine".into(), json!(py_str(&label)?));
    for (key, said) in [("purpose_label", "purpose"), ("input_kind_label", "input")] {
        let v = at(card, key)?;
        if truthy(&v) {
            out.insert(said.into(), json!(py_str(&v)?));
        }
    }
    let mut checked = String::new();
    for c in turn_rs::port::items(&at(card, "checks")?)? {
        if is_mapping(&c)
            && equal(&at(&c, "id")?, &json!("engine_compatible"))
            && equal(&at(&c, "status")?, &json!("pass"))
            && truthy(&at(&c, "label")?)
        {
            checked = py_str(&at(&c, "label")?)?;
            break;
        }
    }
    if !checked.is_empty() {
        out.insert("checked_line".into(), json!(checked));
    }
    let why = ranking_reasons(gate, &py_str(&engine)?)?;
    if !why.is_empty() {
        out.insert("why_this_engine".into(), json!(why));
    }
    out.insert("say".into(), json!(CARD_SAY));
    Ok(Value::Object(out))
}

/// `reply_writer.ranking_reasons(session, engine)`: why the ranking put `engine` first, in its own words (the kept
/// recommendation's fit for it: its rule in words, its reason, its heads-up); [] when none is kept.
fn ranking_reasons(gate: &Value, engine: &str) -> R<Vec<String>> {
    let sel = if is_mapping(gate) {
        at(gate, "selection")?
    } else {
        Value::Null
    };
    let rec = if is_mapping(&sel) {
        at(&sel, "recommendation")?
    } else {
        Value::Null
    };
    if !is_mapping(&rec) {
        return Ok(Vec::new());
    }
    let mut fit = None;
    for f in turn_rs::port::items(&at_or(&rec, "fits")?)? {
        if is_mapping(&f) && text_at(&f, "engine")? == engine {
            fit = Some(f);
            break;
        }
    }
    let Some(fit) = fit else {
        return Ok(Vec::new());
    };
    let rule = text_at(&fit, "rule")?;
    let words = RULE_WORDS
        .iter()
        .find(|(k, _)| *k == rule)
        .map_or("", |(_, w)| w);
    let out = [
        words.to_owned(),
        text_at(&fit, "reason")?,
        text_at(&fit, "heads_up")?,
    ];
    Ok(out
        .iter()
        .map(|x| py_compat::strip(x))
        .filter(|x| !x.is_empty())
        .map(str::to_owned)
        .collect())
}

/// `reply_writer.write(b, conversation=messages, fallback=plain, ..., lookup=_lookup_for(session, card))`.
async fn write(o: &Owed, b: Value, fallback: &str, card: &Value) -> R<Said> {
    let sid = o.session.id.clone();
    let conversation = Value::Array(turn_rs::port::items(&o.session.messages)?);
    // `with_part_check`: each part's treatment as the model sets it, and what the part check settled
    let mut b = b;
    let each = soft(parts_as_set(&sid).await, None)?;
    if let Ok(check) = reply_plan_rs::port::part_check_of(conversation.clone(), each.clone()) {
        let check = check.filter(truthy);
        let each = each.filter(truthy);
        if check.is_some() || each.is_some() {
            let mut part = match at(&b, "part")? {
                v if truthy(&v) => reply_did_rs::port::own_dict(&v)?,
                _ => Map::new(),
            };
            if let Some(c) = check {
                part.insert("part_check".into(), c);
            }
            if let Some(e) = each {
                part.insert("each_part".into(), e);
            }
            b = with(&b, "part", Value::Object(part));
        }
    }
    let b = reply_plan_rs::port::one_story(b)?;
    let check = match read_check(&sid).await {
        Ok(c) => c.unwrap_or_default(),
        Err(_) => Value::Null,
    };
    let about = reply_reads_rs::port::about_of(check, None, now())?;
    let b = with(&b, "about_this_app", about);
    let names = soft(part_names(&sid).await, json!({}))?;
    let b = reply_note_rs::port::with_part_names(b, names)?;
    // `with_part_seen` (the look at the part's pictures, foreseen); `part_views` gives nothing: the chat's route takes
    // no pictures (`chat_sees_pictures`)
    let b = part_look::with_part_seen(b, &conversation, &sid, &o.user).await;
    let mut msgs =
        reply_note_rs::port::messages_for(b.clone(), Some(conversation.clone()), Some(Vec::new()))?;
    let user = o.user.clone();
    for (attempt, cap) in [(1, TIMEOUT_S), (2, RETRY_TIMEOUT_S)] {
        let asked = tokio::time::timeout(
            std::time::Duration::from_secs_f64(cap),
            ask(o, msgs.clone(), &user, card),
        )
        .await;
        let raw = match asked {
            Ok(Ok(raw)) => py_compat::strip(&raw).to_owned(),
            Ok(Err(why)) => {
                eprintln!("chat reply: no answer ({why}) - session={sid}");
                break;
            }
            Err(_) => {
                eprintln!("chat reply: no answer (TimeoutError) - session={sid}");
                break;
            }
        };
        let why = reply_guard_rs::port::check(raw.clone(), b.clone(), Some(conversation.clone()))?;
        if raw.is_empty() {
            continue;
        }
        if attempt == 2 && !reply_guard_rs::port::leaks(raw.clone())?.is_empty() {
            break;
        }
        if why.is_empty() || attempt == 2 {
            return Ok(Said {
                text: raw,
                by_model: true,
            });
        }
        msgs.push(json!({"role": "assistant", "content": raw}));
        msgs.push(json!({"role": "user", "content": format!(
            "One thing in that reply isn't true: {why}. Please write your reply again with that corrected."
        )}));
    }
    let said = fallback.to_owned();
    let text = if reply_guard_rs::port::leaks(said.clone())?.is_empty() {
        said
    } else {
        reply_guard_rs::port::without_internal(said)?
    };
    Ok(Said {
        text,
        by_model: false,
    })
}

/// `asker_with_lookup(lookup)`'s `ask`: one model round after another, each look_up_mesh call answered and the model
/// asked again, until it writes its words (after MAX_LOOKUPS it is asked with no tool). Err with the class when a
/// round raises or answers with a failure.
async fn ask(o: &Owed, messages: Vec<Value>, user: &str, card: &Value) -> Result<String, String> {
    let mut msgs = messages;
    let mut calls = 0;
    loop {
        let mut r = RoundRequest::new(msgs.clone());
        r.job_id = format!("chat-reply-{}", o.session.id);
        r.user_id = user.to_owned();
        r.name = Some(MODEL_NAME.to_owned());
        r.tools = (calls < MAX_LOOKUPS).then(|| vec![tool()]);
        let got = match model_inference::router::call_chat_model(r).await {
            Err(e) => return Err(e.class.clone()),
            Ok(got) if !got.ok() => return Err("RuntimeError".into()),
            Ok(got) => got,
        };
        if got.tool_calls.is_empty() || calls >= MAX_LOOKUPS {
            return Ok(py_compat::strip(&got.assistant_text).to_owned());
        }
        msgs.push(assistant_turn(&got));
        for c in &got.tool_calls {
            calls += 1;
            let raw = if c.arguments.is_empty() {
                "{}"
            } else {
                c.arguments.as_str()
            };
            let args = crate::stored_json::loads_for_ports(raw.as_bytes())
                .filter(is_mapping)
                .unwrap_or_else(|| json!({}));
            let res = if c.name != "look_up_mesh" {
                json!({"not_held": format!("no tool named {} here: answer in words", c.name)})
            } else if calls > MAX_LOOKUPS {
                json!({"not_held": "look_up_mesh limit reached for this reply: answer from what you have"})
            } else {
                lookup(o, &args, card).await?
            };
            eprintln!("chat reply: look_up_mesh - session={}", o.session.id);
            let content = reply_rules_rs::port::dumps(&res)?;
            msgs.push(json!({"role": "tool", "tool_call_id": c.id, "content": content}));
        }
    }
}

/// `agents/loop/provider_round.assistant_turn(result)`: the model's turn as the writer's tool loop sends it back - its
/// words as given ("" when none, where contracts/model_inference's own says None), every tool call, and the reply a
/// protocol must have sent back verbatim when it set one.
fn assistant_turn(got: &model_inference::contract::ModelRoundResult) -> Value {
    let calls: Vec<Value> = got
        .tool_calls
        .iter()
        .map(|c| json!({"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}))
        .collect();
    let mut turn = json!({"role": "assistant", "content": got.assistant_text, "tool_calls": calls});
    if let Some(replay) = got.provider_replay.as_ref().filter(|r| truthy(r)) {
        turn["provider_replay"] = replay.clone();
    }
    turn
}

/// `_lookup_for(session, card)`'s `lookup(args)`: the plan for the next run at the place asked; the ledger read (and
/// synced) for the mesh delivered last, a family's or study's build only (units/study_look.rs).
async fn lookup(o: &Owed, args: &Value, card: &Value) -> Result<Value, String> {
    let sid = o.session.id.clone();
    let rows = reply_did_rs::port::rows_of_card(Some(card.clone()))?;
    let names = soft(part_names(&sid).await, json!({}))?;
    let planned = match plan_step_look(o, args, &rows, &names).await {
        Ok(v) => v,
        Err(e) => json!({ "not_held": format!("the lookup failed ({})", class_of(&e)) }),
    };
    // `build_mesh.adelivered_ref(sid, "")`: the builds read through the ledger's sync (its writes as Python's); a
    // study build delivered last is looked at too (`mesh_lookup.delivered_index`, `look`)
    match study_look::delivered_index(&sid).await {
        Some(index) => study_look::with_delivered(planned, index, args),
        None => Ok(planned),
    }
}

/// `mesh_lookup.plan_step_look(sid, where, rows=..., names=..., session=session)`.
async fn plan_step_look(o: &Owed, args: &Value, rows: &[Value], names: &Value) -> R<Value> {
    let plan = next_run_plan(o, None).await.map_err(raised)?;
    if truthy(&at(&plan, "pending")?) {
        return Ok(json!({ "not_held": PLAN_PENDING }));
    }
    let look = |hit: Option<String>| {
        plan_look_rs::port::planned_look_at(
            Some(plan.clone()),
            Some(args.clone()),
            Some(json!(rows)),
            Some(names.clone()),
            hit,
        )
    };
    // `face_at_mm` is called only where planned_look reaches the point (it says `at_point` then): looked at without
    // a face first, then with the face the part's map has there
    let first = look(None)?;
    if at(&first, "at_point")?.is_null() {
        return Ok(first);
    }
    let Some(point) = plan_look_rs::port::look_point(Some(args.clone()))? else {
        return Ok(first);
    };
    match face_hit(&o.session.id, &point).await {
        Ok(hit) => look(hit),
        Err(e) => Ok(json!({ "not_held": format!("the lookup failed ({})", class_of(&e)) })),
    }
}

/// `face_pick.face_at(sid, [v / 1e3 for v in point])`'s face id (None off the part or with no face map); a point
/// that is not three numbers on a map is numpy's ValueError (`reshape(3)`).
async fn face_hit(sid: &str, point: &[f64]) -> R<Option<String>> {
    let (m, scale) = match face_map::kept(sid).await? {
        face_map::Kept::Map(m, scale) => (m, scale),
        _ => return Ok(None),
    };
    let &[x, y, z] = point else {
        return Err("ValueError: the point is not three numbers".into());
    };
    let point = [x / 1e3, y / 1e3, z / 1e3];
    let mut asked = false;
    let mut got = face_hits_rs::port::face_at_on(&m, scale, point, None, || {
        asked = true;
        json!({})
    })?;
    if asked {
        let names = face_map::part_names(sid).await;
        got = face_hits_rs::port::face_at_on(&m, scale, point, None, || names)?;
    }
    let id = at(&got, "id").unwrap_or_default();
    Ok(if truthy(&id) {
        Some(py_str(&id)?)
    } else {
        None
    })
}

// ------------------------------------------------------------------------------------------------ kept

/// The reply kept: the session read again (scoped to the caller) under its row lock; unless it went or the reply is no
/// longer owed to the same note, the one-place ask left waiting in the gate and the message appended. Ok(false) when
/// nothing was written.
async fn keep(o: &Owed, p: &crate::auth::Principal, reply: &str) -> R<bool> {
    let Ok(sid) = uuid::Uuid::parse_str(&o.session.id) else {
        return Ok(false);
    };
    if !crate::units::card_view::owned(p, sid).await? {
        return Ok(false);
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let row = sqlx::query(
        "SELECT messages::text AS messages, intake_gate::text AS intake_gate, user_notes::text AS user_notes, \
         job_id, owner_id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(row) = row else { return Ok(false) };
    let fresh = CardSession::of_row(sid, &row)?;
    if owed_note(&fresh)?
        .as_ref()
        .is_none_or(|n| !equal(n, &o.note))
    {
        return Ok(false);
    }
    let waiting = plan_talk_rs::port::waiting_ask(o.note.clone(), o.view.clone(), o.nid.clone())?;
    let gate = match waiting {
        Some(w) => {
            // `keep_one_place_ask`: the gate with the ask, as `set_intake_gate` stores it (empty values pruned)
            let mut gate = if truthy(&fresh.intake_gate) {
                reply_did_rs::port::own_dict(&fresh.intake_gate)?
            } else {
                Map::new()
            };
            gate.insert(
                WAITING_KEY.into(),
                Value::Object(reply_did_rs::port::own_dict(&w)?),
            );
            gate.retain(|_, v| truthy(v));
            Some(if gate.is_empty() {
                Value::Null
            } else {
                Value::Object(gate)
            })
        }
        None => None,
    };
    let content = engine_text_rs::port::without_tool_names(reply.to_owned())?;
    let mut messages = turn_rs::port::items(&fresh.messages)?;
    messages.push(json!({"role": "assistant", "content": content}));
    let written = crate::stored_json::dumps(&crate::stored_json::from_port(Value::Array(messages)));
    match gate {
        Some(gate) => {
            let gate = (!gate.is_null())
                .then(|| crate::stored_json::dumps(&crate::stored_json::from_port(gate)));
            sqlx::query(
                "UPDATE chat_sessions SET messages = $2::jsonb, intake_gate = $3::jsonb, updated_at = now() \
                 WHERE chat_sessions.id = $1",
            )
            .bind(sid)
            .bind(written)
            .bind(gate)
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        }
        None => {
            sqlx::query("UPDATE chat_sessions SET messages = $2::jsonb, updated_at = now() WHERE chat_sessions.id = $1")
                .bind(sid)
                .bind(written)
                .execute(&mut *tx)
                .await
                .map_err(col)?;
        }
    }
    tx.commit().await.map_err(col)?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `reply_writer.plan_card_said` past its build_brief, as CPython answered these cards and gates (build_brief
    /// patched to give the card; rust/tools/check_parts.sh covers it end to end).
    const SAID: &str = r#"[[{}, null, {"rule": "CHAT-N11", "engine": "not chosen yet: the app picks it from the part check once the check is done and confirmed, and the plan card names it then - say that; never name an engine before the card does"}], [{"engine": "gmsh"}, null, {"rule": "CHAT-N11", "engine": "not chosen yet: the app picks it from the part check once the check is done and confirmed, and the plan card names it then - say that; never name an engine before the card does"}], [{"engine": "gmsh", "engine_label": "Gmsh", "purpose_label": "Static stress", "input_kind_label": "", "checks": [{"id": "engine_compatible", "status": "warn", "label": "x"}, 5, {"id": "engine_compatible", "status": "pass", "label": 12}]}, {"selection": {"recommendation": {"fits": [{"engine": "netgen"}, {"engine": "gmsh", "rule": "ENG-2", "reason": "  fast  ", "heads_up": "\u3000"}]}}}, {"rule": "CHAT-N11", "engine": "Gmsh", "purpose": "Static stress", "checked_line": "12", "why_this_engine": ["the home engine for this shape", "fast"], "say": "the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what the card says it does with this part) - never another mesher, never general knowledge about one"}], [{"engine": 7, "engine_label": ["a"], "checks": "xy"}, {"selection": {"recommendation": {"fits": [{"engine": 7, "rule": "ENG-99", "reason": 0, "heads_up": "careful"}]}}}, {"rule": "CHAT-N11", "engine": "['a']", "why_this_engine": ["careful"], "say": "the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what the card says it does with this part) - never another mesher, never general knowledge about one"}], [{"engine": "gmsh", "engine_label": "G"}, {"selection": {"recommendation": {}}}, {"rule": "CHAT-N11", "engine": "G", "say": "the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what the card says it does with this part) - never another mesher, never general knowledge about one"}], [{"engine": "gmsh", "engine_label": "G"}, {"selection": {"recommendation": {"fits": 5}}}, "TypeError: 'int' object is not iterable"], [{"engine": "gmsh", "engine_label": "G"}, {"selection": {"recommendation": {"fits": {"gmsh": 1}}}}, {"rule": "CHAT-N11", "engine": "G", "say": "the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what the card says it does with this part) - never another mesher, never general knowledge about one"}], [{"engine": "gmsh", "engine_label": "G"}, {"selection": [1]}, {"rule": "CHAT-N11", "engine": "G", "say": "the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what the card says it does with this part) - never another mesher, never general knowledge about one"}], [{"engine": "gmsh", "engine_label": "G"}, [1], {"rule": "CHAT-N11", "engine": "G", "say": "the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what the card says it does with this part) - never another mesher, never general knowledge about one"}]]"#;

    #[test]
    fn the_card_is_said_as_python_says_it() {
        let cases: Vec<Value> = serde_json::from_str(SAID).unwrap_or_default();
        assert_eq!(cases.len(), 9);
        for c in cases {
            let got = card_said(&c[0], &c[1]);
            match &c[2] {
                Value::String(e) => assert_eq!(got.err().as_deref(), Some(e.as_str()), "{c}"),
                want => assert_eq!(got.ok().as_ref(), Some(want), "{c}"),
            }
        }
    }
}
