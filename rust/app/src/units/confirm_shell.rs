//! The confirm's shell settle on Opus's FEA part when the file is a surface, or one whose surface reading is still to
//! come (api/v1/geometry.confirm_check, SURF-6 / SHSTAGE-5 / SHSTAGE-8 / CHAT-llm11, written by agent AE): the stage's
//! fold for the surface (`surface_check.view(facts, None, live=...)`: no word of the user's is read on Opus's part),
//! the choice it settles (`shell_check.settle`: always a shell, by "surface file"), the shell's elements as the team's
//! standard starts them (`shell_elements.start(None, standard=...)` and `settle`, shell-elements-rs over the standard
//! `meshing_standard_service.for_dispatch` reads), the model's per-part mix (`model_spec.plan_mix`) and the
//! declaration's words for it (`shell_check.declaration_words` / `mix_declaration_words`). The fold's line is
//! surface-lines-rs (`surface_run.line` / `skins_line`); the readings of the facts are fea-check-rs's surface helpers
//! and shell-thickness-rs.
//!
//! `view` and `settle` are glued here for the one view Opus's part makes (a surface's, `said` and `mesh_as` a shell);
//! `declaration_words` for its settled choice (a shell by "surface file"). Python raises nowhere in them but in the
//! ported pieces, whose `AttributeError`, `TypeError`, `KeyError` and `ValueError` the caller answers as the handler's
//! 500 (nothing is written before them on this path but the fixed unit's binding, which the caller has made).

use serde_json::{Value, json};
use sqlx::Row;

use super::super::model_card::{self, Fail};
use crate::stored_json;

/// `shell_check.SURFACE_HEAD`.
const SURFACE_HEAD: &str = "Meshed as: a shell - plate elements on the surface as given, in Nastran, CalculiX, Abaqus and \
Ansys files.";
/// `shell_check.MIX_HEAD` (its `{mix}` filled by `mix_declaration_words`).
const MIX_HEAD: (&str, &str) = (
    "Meshed as: a shell and solid mix, each part as the user set it - ",
    ". The shells are plate elements on their mid-surfaces, the solids tetrahedra, joined in one model where they meet.",
);
/// `surface_check.PENDING_LABEL`.
const PENDING_LABEL: &str = "No closed solid: it is being read as a surface, to mesh as a shell.";

/// Why the settle stopped: Python's handler raises there (`Raised`), or the request is Python's.
pub(super) enum Stop {
    Raised(String),
    Python(String),
}

type R<T> = Result<T, Stop>;

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// A ported piece's answer: Python's own exception (the gate compares them) is raised in the handler, uncaught.
fn raising<T>(got: Result<T, String>) -> R<T> {
    got.map_err(|e| {
        let class = e.split(':').next().unwrap_or_default();
        if matches!(
            class,
            "AttributeError" | "TypeError" | "KeyError" | "ValueError"
        ) {
            Stop::Raised(e)
        } else {
            Stop::Python(e)
        }
    })
}

/// Python `str.strip()`.
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// What the settle sets on the form (`model_copy(update=...)`), in the handler's order.
pub(super) struct Settled {
    /// `joined_by_rule` and `gap_summary`, when the facts hold an assembly view (`asm is not None`).
    pub(super) gap_summary: Option<Value>,
    pub(super) fea_mesh_as: Value,
    pub(super) fea_mix_summary: Value,
    pub(super) fea_shell_thickness_mm: Value,
    pub(super) fea_mesh_as_picked: Value,
    pub(super) mesh_as_summary: Value,
}

/// The settle for a surface (`pending`: its reading still to come), from `_view = surface_check.view(facts, None,
/// live)` to the form's update, nothing written.
pub(super) async fn surface(
    sid: &str,
    organization_id: &str,
    facts: &Value,
    pending: bool,
    asm: &Value,
) -> R<Settled> {
    // `surface_check.view`: `thickness_of(None)` reads no text
    let got = raising(shell_thickness_rs::port::read_data(json!([])))?;
    let (mm, given) = (got["mm"].clone(), truthy(&got["mm"]));
    let reading = raising(fea_check_rs::port::surface::reading_of(facts))?;
    let r = reading.filter(truthy).unwrap_or_else(|| json!({}));
    let two = stored_json::dict(&r)
        .and_then(|m| m.get("two_skins"))
        .filter(|t| stored_json::dict(t).is_some())
        .cloned();
    let label = if pending {
        PENDING_LABEL.to_owned()
    } else if let Some(two) = two.filter(truthy) {
        // `skins_line({"two_skins": {**two, "user_mm": got.mm if got.given else None}})`
        let mut with_user = stored_json::dict(&two).cloned().unwrap_or_default();
        with_user.insert(
            "user_mm".into(),
            if given { mm.clone() } else { Value::Null },
        );
        raising(surface_lines_rs::port::skins_line(
            json!({ "two_skins": Value::Object(with_user) }),
        ))?
    } else {
        raising(surface_lines_rs::port::line(mm.clone()))?
    };
    // `shell_check.settle(view)`: the view says a shell and means one - {"mesh_as": "shell", "picked": "shell",
    // "by": "surface file", "why": its label}
    let gap_summary = if asm.is_null() {
        None
    } else {
        Some(json!(raising(confirmation_words_rs::port::gap_summary(
            asm.clone()
        ))?))
    };
    // SHSTAGE-8: the shell's elements, as the team's standard starts them (no word of the user's on Opus's part)
    let standard = meshing_standard(organization_id).await;
    let started = raising(shell_elements_rs::port::start(None, standard, None))?;
    let elements = raising(shell_elements_rs::port::settle(Some(started)))?;
    let elements_words = raising(turn_rs::port::py_str(&elements["words"]))?;
    let mix = plan_mix(sid).await?;
    // `" ".join(w for w in (mix_declaration_words(_mix) if _mix else declaration_words(_settled), words) if w)`
    let head = if mix.is_empty() {
        let why = py_strip(&label);
        py_strip(&format!("{SURFACE_HEAD} {why}")).to_owned()
    } else {
        let m = py_strip(&mix).trim_end_matches('.');
        if m.is_empty() {
            String::new()
        } else {
            format!("{}{m}{}", MIX_HEAD.0, MIX_HEAD.1)
        }
    };
    let summary: Vec<&str> = [head.as_str(), elements_words.as_str()]
        .into_iter()
        .filter(|w| !w.is_empty())
        .collect();
    Ok(Settled {
        gap_summary,
        fea_mesh_as: json!("shell"),
        fea_mix_summary: json!(mix),
        // (`(_view or {}).get("thickness_mm") if (_view or {}).get("surface") else None`: the view is a surface's)
        fea_shell_thickness_mm: mm,
        fea_mesh_as_picked: json!("shell (surface file)"),
        mesh_as_summary: json!(summary.join(" ")),
    })
}

/// `model_spec.plan_mix(session)` (as units/plan_brief.rs reads it, over model_card's reads): mix_words for the model as
/// it stands; "" while nothing is held or when anything raises. A stored document only Python reads is Python's.
async fn plan_mix(sid: &str) -> R<String> {
    let got: Result<String, Fail> = async {
        let record = if sid.is_empty() {
            json!({})
        } else {
            model_card::load(sid).await?
        };
        if !truthy(&record)
            || turn_rs::port::equal(
                &model_card::port(turn_rs::port::at(&record, "route"))?,
                &json!("flow"),
            )
        {
            return Ok(String::new());
        }
        let Some(facts) = model_card::facts(sid).await? else {
            return Ok(String::new());
        };
        if !model_card::port(model_spec_view_rs::port::_held(Some(record.clone())))? {
            return Ok(String::new());
        }
        let spec = model_card::port(model_spec_view_rs::port::spec_of(
            record,
            Some(facts.clone()),
        ))?;
        model_card::port(model_spec_view_rs::port::mix_words(Some(spec), Some(facts)))
    }
    .await;
    match got {
        Ok(mix) => Ok(mix),
        Err(Fail::Raised(e)) => {
            eprintln!("model spec: the plan's mix was not read ({e})");
            Ok(String::new())
        }
        Err(Fail::Python(e)) => Err(Stop::Python(e)),
    }
}

/// `api/v1/geometry._meshing_standard_of` (`meshing_standard_service.for_dispatch`, `engines/meshing_standard.snapshot`;
/// read as units/press_start.rs reads it): None with no organisation, no standard, or one that cannot be read.
async fn meshing_standard(org: &str) -> Option<Value> {
    if org.is_empty() {
        return None;
    }
    let Some(Some(id)) = crate::validation::stdlib_uuid(org) else {
        return None;
    };
    let col = |e: sqlx::Error| e.to_string();
    let got: Result<Option<Value>, String> = async {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let row = sqlx::query(
            "SELECT text, reading::text AS reading, shell_elements, shell_elements_set, updated_by, updated_at \
             FROM organization_meshing_standards WHERE organization_meshing_standards.organization_id = $1",
        )
        .bind(id)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
        let Some(r) = row else { return Ok(None) };
        let text: String = r.try_get("text").map_err(col)?;
        let reading = match r.try_get::<Option<String>, _>("reading").map_err(col)? {
            None => Value::Null,
            Some(raw) => {
                stored_json::loads_for_ports(raw.as_bytes()).ok_or("reading: not JSON")?
            }
        };
        let shell: String = r.try_get("shell_elements").map_err(col)?;
        let shell_set: bool = r.try_get("shell_elements_set").map_err(col)?;
        let by: String = r.try_get("updated_by").map_err(col)?;
        let at: Option<chrono::DateTime<chrono::Utc>> = r.try_get("updated_at").map_err(col)?;
        // `snapshot(text, reading, updated_by=..., updated_at=_iso(row.updated_at) or "", ...)`
        let t = py_compat::strip(&text);
        let pick = py_compat::strip(&shell).to_lowercase();
        let tri = pick == "triangles";
        if t.is_empty() && !tri {
            return Ok(None);
        }
        let mut out = serde_json::Map::new();
        out.insert("text".into(), json!(t.chars().take(24000).collect::<String>()));
        if tri {
            out.insert("shell_elements".into(), json!("triangles"));
        } else if shell_set && pick == "quads" {
            out.insert("shell_elements".into(), json!("quads"));
            out.insert("shell_elements_set".into(), json!(true));
        }
        if let Some(m) = stored_json::dict(&reading)
            && m.get("arguments").is_some_and(Value::is_string)
            && m.get("key").is_some_and(truthy)
        {
            out.insert(
                "reading".into(),
                json!({"key": turn_rs::port::py_str(&m["key"])?, "arguments": m["arguments"]}),
            );
        }
        if !by.is_empty() {
            out.insert("updated_by".into(), json!(by));
        }
        if let Some(at) = at {
            use chrono::Timelike as _;
            let iso = if at.nanosecond() / 1000 == 0 {
                at.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
            } else {
                at.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
            };
            out.insert("updated_at".into(), json!(iso));
        }
        Ok(Some(Value::Object(out)))
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("geometry check: the meshing standard could not be read ({e})");
        None
    })
}
