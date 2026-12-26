//! The older routes' plan card as the intake builds it (`application/intake_brief.build_brief`), shared by the units
//! that put it up or say it: the session's columns read here, then what the card reads beside them - the stored check's
//! thermal view (`_thermal_view`) and loose-surface count (`loose_surface.of_session`), and on an FEA part the model as
//! last read (`model_spec.plan_mix`, `plan_kinds`, `plan_sizes`, `card_read.first_read_pending`: model_card.rs) - and
//! the card made from them by the gated ports of its pure modules: rust/brief-card-rs (`brief_card.brief_of`: the
//! fields, the boundaries and why, the shell or mix, the repair choice and plan, the user's notes, the mesh rows),
//! rust/brief-checks-rs (`brief_checks.checks_of`, over validation-rs's compatibility gate) and rust/brief-labels-rs
//! (`brief_labels.loose_said`, `labelled`). (Added by agent UU.)
//!
//! Python's, said as `Fail::Python` for the caller to hand the request over before anything is written: a whole thermal
//! model's job sheet (`thermal_wording.job_sheet` reads the engine catalogue's source formats and the snap grid's
//! plans, not ported), a stored document only Python's `json.loads` reads (model_card.rs's rule), and a value holding
//! half of a surrogate pair (the brief's ports do not carry it). `Fail::Raised` is build_brief raising, which each
//! caller's own `except` decides (`approval.approved_card`: no card; `reply_writer.plan_card_said`: said as not chosen).

use serde_json::{Value, json};
use sqlx::Row;
use turn_rs::port::{at, equal, is_mapping};
use vocabulary_rs::port::truthy;

use super::model_card::{self, CardSession, F, Fail, port};

/// `engines/fea_review.FEA_PURPOSE`.
const FEA_PURPOSE: &str = "structural";
/// model_spec.ROUTE_FLOW.
const ROUTE_FLOW: &str = "flow";

/// The session as build_brief reads it: its columns as `brief_card.BRIEF_FIELDS` names them (`fields`), and the
/// columns model_card.rs's reads take (`card`).
#[derive(Clone, Debug, PartialEq)]
pub(in crate::units) struct BriefSession {
    pub(in crate::units) fields: Value,
    pub(in crate::units) card: CardSession,
}

impl BriefSession {
    /// The session's row, whoever owns it (the caller reads the scope); None when there is no such session; Err for a
    /// JSON column only Python's `json.loads` reads.
    pub(in crate::units) async fn read(sid: uuid::Uuid) -> Result<Option<BriefSession>, String> {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let row = sqlx::query(
            "SELECT request_txt, purpose, mesh_engine, input_kind, dimensionality, requested_mesh_fidelity, domain, \
             intake_patches::text AS intake_patches, engine_params::text AS engine_params, review_brief_txt, \
             intake_submitted, messages::text AS messages, user_notes::text AS user_notes, \
             intake_gate::text AS intake_gate, job_id, owner_id FROM chat_sessions WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
        let Some(r) = row else { return Ok(None) };
        let card = CardSession::of_row(sid, &r)?;
        let col = |e: sqlx::Error| e.to_string();
        let text = |name: &str| -> Result<Value, String> {
            Ok(json!(r.try_get::<Option<String>, _>(name).map_err(col)?))
        };
        let doc = |name: &str| -> Result<Value, String> {
            match r.try_get::<Option<String>, _>(name).map_err(col)? {
                None => Ok(Value::Null),
                Some(raw) => crate::stored_json::loads_for_ports(raw.as_bytes())
                    .ok_or_else(|| format!("{name}: not JSON as stored")),
            }
        };
        let submitted: Option<bool> = r.try_get("intake_submitted").map_err(col)?;
        let fields = json!({
            "request_txt": text("request_txt")?,
            "purpose": text("purpose")?,
            "mesh_engine": text("mesh_engine")?,
            "input_kind": text("input_kind")?,
            "dimensionality": text("dimensionality")?,
            "requested_mesh_fidelity": text("requested_mesh_fidelity")?,
            "domain": text("domain")?,
            "intake_patches": doc("intake_patches")?,
            "engine_params": doc("engine_params")?,
            "review_brief_txt": text("review_brief_txt")?,
            "intake_submitted": submitted,
            "messages": card.messages.clone(),
            "user_notes": card.user_notes.clone(),
            "intake_gate": card.intake_gate.clone(),
        });
        Ok(Some(BriefSession { fields, card }))
    }
}

/// Whether a value holds half of a surrogate pair as the stored documents' reader hands it over (`$utf16`,
/// `$codepoints`): the brief's ports do not carry it.
pub(in crate::units) fn halves(v: &Value) -> bool {
    match v {
        Value::Array(a) => a.iter().any(halves),
        Value::Object(m) => {
            (m.len() == 1 && (m.contains_key("$utf16") || m.contains_key("$codepoints")))
                || m.values().any(halves)
        }
        _ => false,
    }
}

fn python_if_halves(v: &Value) -> F<()> {
    if halves(v) {
        return Err(Fail::Python(
            "a value holding half of a surrogate pair (the brief's ports do not carry it)".into(),
        ));
    }
    Ok(())
}

/// `messages or []`.
fn or_list(v: &Value) -> Value {
    if truthy(v) { v.clone() } else { json!([]) }
}

/// `_is_fea(_clean(purpose))` of a text column.
pub(in crate::units) fn fea_purpose(purpose: &Value) -> bool {
    purpose
        .as_str()
        .is_some_and(|p| p.trim_matches(display_names_rs::port::py_space) == FEA_PURPOSE)
}

/// `model_spec.plan_mix(session)`: mix_words for the model as it stands; "" when nothing is held. Never raises.
async fn plan_mix(session: &CardSession) -> F<String> {
    let got: F<String> = async {
        let record = if session.id.is_empty() {
            json!({})
        } else {
            model_card::load(&session.id).await?
        };
        if !truthy(&record) || equal(&port(at(&record, "route"))?, &json!(ROUTE_FLOW)) {
            return Ok(String::new());
        }
        let Some(facts) = model_card::facts(&session.id).await? else {
            return Ok(String::new());
        };
        if !port(model_spec_view_rs::port::_held(Some(record.clone())))? {
            return Ok(String::new());
        }
        let spec = port(model_spec_view_rs::port::spec_of(
            record,
            Some(facts.clone()),
        ))?;
        port(model_spec_view_rs::port::mix_words(Some(spec), Some(facts)))
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("model spec: the plan's mix was not read ({e})");
            Ok(String::new())
        }
        got => got,
    }
}

/// `geometry_check.read_check(sid)` where its caller catches every exception: None for one (a store or JSON failure).
async fn check_or_none(sid: &str) -> F<Option<Value>> {
    match model_card::read_check(sid).await {
        Ok(check) => Ok(check),
        Err(Fail::Raised(_)) => Ok(None),
        Err(python) => Err(python),
    }
}

/// `(check or {}).get(key)` inside an `except`: None when it raises (a check that is no dict).
fn check_field(check: &Option<Value>, key: &str) -> Value {
    match check {
        Some(c) if truthy(c) => at(c, key).unwrap_or(Value::Null),
        _ => Value::Null,
    }
}

/// `intake_brief.build_brief(session, part_matches=..., stage_plan=...)`: the request card, None when no requirement
/// was captured. `part_matches` and `stage_plan` as build_brief takes them (None: not given).
pub(in crate::units) async fn build_brief(
    session: &BriefSession,
    part_matches: Option<Value>,
    stage_plan: Option<Value>,
) -> F<Option<Value>> {
    // `if session is None or not _clean(getattr(session, "request_txt", None))`: no read
    let captured = session.fields["request_txt"]
        .as_str()
        .is_some_and(|t| !t.trim_matches(display_names_rs::port::py_space).is_empty());
    if !captured {
        return Ok(None);
    }
    python_if_halves(&session.fields)?;
    for v in part_matches.iter().chain(stage_plan.iter()) {
        python_if_halves(v)?;
    }
    let sid = session.card.id.clone();
    let messages = or_list(&session.card.messages);
    // `_thermal_view(session)`: the stored check's thermal view when the declaration is a whole thermal model's
    let thermal = port(geometry_declaration_rs::port::thermal_declared(Some(
        messages.clone(),
    )))?;
    let check = check_or_none(&sid).await?;
    if thermal {
        let view = check_field(&check, "thermal");
        if is_mapping(&view) && truthy(&view) {
            return Err(Fail::Python(
                "a whole thermal model's job sheet (thermal_wording.job_sheet) is Python's".into(),
            ));
        }
    }
    // an FEA part's model as last read
    let fea = if fea_purpose(&session.fields["purpose"]) {
        let mix = plan_mix(&session.card).await?;
        let kinds = model_card::plan_kinds(&session.card).await?;
        let sizes = model_card::plan_sizes(&session.card).await?;
        let reading = model_card::first_read_pending(&session.card).await?;
        let reads = json!({"mix": mix, "kinds": kinds, "sizes": sizes, "reading": reading});
        python_if_halves(&reads)?;
        Some(reads)
    } else {
        None
    };
    // `loose_surface.of_session(sid)`: mostly_loose of the stored check's facts, None for any failure
    let loose = if sid.is_empty() {
        Value::Null
    } else {
        match port(loose_chat_rs::port::mostly_loose(Some(check_field(
            &check, "facts",
        )))) {
            Ok(v) => v,
            Err(Fail::Raised(e)) => {
                eprintln!("loose surface: the check's count was not read ({e})");
                Value::Null
            }
            Err(python) => return Err(python),
        }
    };
    let brief = port(brief_card_rs::port::brief_of(
        session.fields.clone(),
        None,
        fea,
        Some(loose),
        part_matches,
        stage_plan,
    ))?;
    let Some(mut brief) = brief else {
        return Ok(None);
    };
    let said = port(brief_labels_rs::port::loose_said(brief.clone()))?;
    let checks = port(brief_checks_rs::port::checks_of(brief.clone(), said))?;
    match brief.as_object_mut() {
        Some(m) => {
            m.insert("checks".into(), Value::Array(checks));
        }
        None => return Err(Fail::Python("a brief that is no plain dict".into())),
    }
    port(brief_labels_rs::port::labelled(brief)).map(Some)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn halves_are_found_anywhere() {
        assert!(halves(&json!({"a": [1, {"$utf16": [55357]}]})));
        assert!(halves(&json!([{"$codepoints": [55357]}])));
        assert!(!halves(&json!({"$utf16": [1], "b": 2})));
        assert!(!halves(&json!({"a": "plain", "b": [1, 2.5, null]})));
    }

    #[test]
    fn fea_purpose_is_stripped() {
        assert!(fea_purpose(&json!(" structural\u{3000}")));
        assert!(!fea_purpose(&json!("structural_x")));
        assert!(!fea_purpose(&Value::Null));
    }
}
