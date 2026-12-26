//! A family's end, as versions' `study_ended` hook makes it (`version_service.study_ended` -> `finish_family`) when
//! no member's version is written: the family proposal started last read (`find_proposals(study_id=..., kind=
//! "family")`), each member with the build that stands for it (`_members`: its newest delivered try, else its newest,
//! through the ledger), the members saved before kept as "saved before", the proposal marked done with the roles
//! saved, then the finished family card (`family_card_done`: a row per mesh named the picker's way, its cells, h and
//! worst shape; the ratios; the shared fix; the set it was saved in) put up through `ws_registry.emit_card` in the
//! chat of the study's last family proposal.
//!
//! Python's, decided before anything is counted (`foreseen`, reads only - the ledger is peeked at, never synced
//! then): a member whose standing build is delivered and not saved before (its version is written: the files copied
//! from the study's outputs, the archive, the row - `_write_version`), a payload of another shape than the family's
//! own, a member's try that is a build of a job, or any try while a job of the part is not in the ledger yet (the
//! ledger's sync may give it a reserved row and move that row's status), and a card this side does not make (a value
//! the card's words read otherwise). The card's words are made here from version-service-rs
//! (`family_table`, `count_words`, `value_words`, `fix_card_words`), build-slots-rs (`said`) and measured-setup-rs
//! (`format(x, ".3g")`).

use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::units::study_engine::{R, col, pool};

/// A `version_proposals` row of a family, as `SqlStore._row` gives what is read here.
struct Proposal {
    id: String,
    session_id: String,
    status: String,
    payload: Value,
}

/// `store().find_proposals(study_id=study, kind="family")`, by creation then id.
async fn proposals(conn: &mut sqlx::PgConnection, study: &str) -> R<Vec<Proposal>> {
    let rows = sqlx::query(
        "SELECT id, session_id::text AS session_id, status, payload::text AS payload FROM version_proposals \
         WHERE version_proposals.study_id = $1 AND version_proposals.kind = 'family' \
         ORDER BY version_proposals.created_at, version_proposals.id",
    )
    .bind(study)
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    rows.iter()
        .map(|r| {
            let raw: Option<String> = r.try_get("payload").map_err(col)?;
            Ok(Proposal {
                id: r.try_get("id").map_err(col)?,
                session_id: r.try_get("session_id").map_err(col)?,
                status: r.try_get("status").map_err(col)?,
                payload: match raw {
                    None => Value::Null,
                    Some(raw) => crate::stored_json::loads_for_ports(raw.as_bytes())
                        .ok_or("a family payload only Python reads")?,
                },
            })
        })
        .collect()
}

/// The payload as `finish_family` reads it here: each member's role and tries (`m.get("build")`, then
/// `reversed(m.get("earlier") or [])`, the truthy ones), the roles saved before; None for any other shape.
struct Pay {
    pay: Map<String, Value>,
    plan: Vec<(String, Vec<i64>)>,
    saved: Vec<String>,
}

/// A JSON value with no store marker in it (a dict the bindings would read as a Python value of another kind).
fn plain(v: &Value) -> bool {
    match v {
        Value::Object(m) => !m.keys().any(|k| k.starts_with('$')) && m.values().all(plain),
        Value::Array(a) => a.iter().all(plain),
        _ => true,
    }
}

fn pay_of(v: &Value) -> Option<Pay> {
    let pay = v.as_object()?;
    if !plain(v) {
        return None;
    }
    let mut plan = Vec::new();
    for m in pay.get("plan")?.as_array()? {
        let m = m.as_object()?;
        let role = m.get("role")?.as_str()?.to_owned();
        let mut tries = Vec::new();
        match m.get("build") {
            None | Some(Value::Null) => {}
            Some(b) => tries.push(b.as_i64()?),
        }
        match m.get("earlier") {
            None | Some(Value::Null) => {}
            Some(Value::Array(xs)) => {
                for x in xs.iter().rev() {
                    tries.push(x.as_i64()?);
                }
            }
            Some(_) => return None,
        }
        tries.retain(|n| *n != 0);
        plan.push((role, tries));
    }
    let saved = match pay.get("saved") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(xs)) => xs
            .iter()
            .map(|x| x.as_str().map(str::to_owned))
            .collect::<Option<_>>()?,
        Some(_) => return None,
    };
    // the card's own reads: the set's and the family's names said as they are
    pay.get("set")?.as_str()?;
    pay.get("name")?.as_str()?;
    Some(Pay {
        pay: pay.clone(),
        plan,
        saved,
    })
}

/// One member as `_members` gives it: its role, the build that stands for it, that build as the ledger reads it.
struct Member {
    role: String,
    build: Option<i64>,
    build_obj: Option<Value>,
    saved_before: bool,
}

/// `_delivered(build)`: a build with a delivered mesh.
fn delivered(b: &Value) -> bool {
    matches!(
        b.get("status").and_then(Value::as_str),
        Some("passed" | "notes" | "concerns" | "not_reviewed")
    )
}

/// `_members(session_id, pay)` with the ledger's builds by number (`get_build`), and whether each was saved before.
fn members(pay: &Pay, build: impl Fn(i64) -> Option<Value>) -> Vec<Member> {
    pay.plan
        .iter()
        .map(|(role, tries)| {
            let built: Vec<(i64, Option<Value>)> = tries.iter().map(|n| (*n, build(*n))).collect();
            let (n, b) = built
                .iter()
                .find(|(_, b)| b.as_ref().is_some_and(delivered))
                .or_else(|| built.first())
                .map_or((None, None), |(n, b)| (Some(*n), b.clone()));
            Member {
                role: role.clone(),
                build: n,
                build_obj: b,
                saved_before: pay.saved.contains(role),
            }
        })
        .collect()
}

/// A member whose version `finish_family` writes (its standing build delivered, its role not saved before).
fn writes_version(m: &Member) -> bool {
    !m.saved_before && m.build_obj.as_ref().is_some_and(delivered)
}

/// `float` of a table's number (`_num`: a float or None).
fn number(v: &Value) -> Option<f64> {
    v.as_f64()
}

/// `int(x)` of a float, as text.
fn int_text(x: f64) -> R<String> {
    if !x.is_finite() {
        return Err(format!("int() of {x}"));
    }
    let t = x.trunc();
    Ok(if t == 0.0 {
        "0".to_owned()
    } else {
        format!("{t:.0}")
    })
}

/// `family_card_done(study_id, pay, members, names)`: the finished family card.
fn family_card(study_id: &str, pay: &Pay, members: &[Member], names: &Value) -> R<Value> {
    let dims = match pay.pay.get("dims") {
        Some(v) if vocabulary_rs::port::truthy(v) => {
            i64::try_from(&turn_rs::port::py_int(v)?).map_err(|e| e.to_string())?
        }
        _ => 3,
    };
    let rows_in: Vec<Value> = members
        .iter()
        .map(|m| json!({"role": m.role, "build": m.build, "build_obj": m.build_obj}))
        .collect();
    let table = version_service_rs::port::family_table(Value::Array(rows_in), dims)?;
    let said = |n: &Value| build_slots_rs::port::said(names.clone(), n.clone(), true);
    let mut rows: Vec<Value> = Vec::new();
    let empty = Vec::new();
    let table_members = table["members"].as_array().unwrap_or(&empty);
    for m in table_members {
        let role = display_names_rs::port::capitalize(m["role"].as_str().ok_or("a role")?);
        if m["delivered"] != json!(true) {
            let words = if vocabulary_rs::port::truthy(&m["build"]) {
                format!("{} was not delivered", said(&m["build"])?)
            } else {
                "not built".to_owned()
            };
            rows.push(json!([role, words]));
            continue;
        }
        let mut bits = vec![said(&m["build"])?];
        if vocabulary_rs::port::truthy(&m["cells"]) {
            let cells = number(&m["cells"]).ok_or("cells")?;
            bits.push(format!(
                "{} cells",
                version_service_rs::port::count_words(cells)?
            ));
        }
        if vocabulary_rs::port::truthy(&m["h_mm"]) {
            let h = number(&m["h_mm"]).ok_or("h")?;
            bits.push(format!("h {} mm", measured_setup_rs::port::g(h, 3)));
        }
        if !m["worst_shape"].is_null() {
            bits.push(format!(
                "worst shape {}",
                version_service_rs::port::value_words(
                    "worst_shape".into(),
                    m["worst_shape"].clone()
                )?
            ));
        }
        if !m["under_floor"].is_null() {
            let under = number(&m["under_floor"]).ok_or("under_floor")?;
            bits.push(format!("{} under the floor", int_text(under)?));
        }
        rows.push(json!([role, bits.join(" · ")]));
    }
    let mut measured = Vec::new();
    for r in table["ratios"].as_array().unwrap_or(&empty) {
        if vocabulary_rs::port::truthy(r) {
            let r = r.as_f64().ok_or("a ratio that is no float")?;
            measured.push(format!("{r:.2}"));
        }
    }
    if !measured.is_empty() {
        rows.push(json!(["Ratio", measured.join(" · ")]));
    }
    if pay.pay.get("mode") == Some(&json!("as_set")) {
        rows.push(json!([
            "Bad spots",
            "Built once, as asked: bad spots left as they are"
        ]));
    } else if let Some(fix) = pay
        .pay
        .get("shared_fix")
        .filter(|f| vocabulary_rs::port::truthy(f))
    {
        rows.push(json!([
            "Same fix",
            version_service_rs::port::fix_card_words(fix.clone())?
        ]));
    }
    let set = pay.pay["set"].as_str().unwrap_or_default();
    let saved = members.iter().filter(|m| m.saved_before).count();
    rows.push(json!([
        "Saved as",
        if saved == members.len() {
            set.to_owned()
        } else {
            format!("{set} ({saved} of {})", members.len())
        }
    ]));
    let builds: Vec<Value> = table_members
        .iter()
        .filter(|m| m["delivered"] == json!(true) && vocabulary_rs::port::truthy(&m["build"]))
        .map(|m| m["build"].clone())
        .collect();
    let name = pay.pay["name"].as_str().unwrap_or_default();
    Ok(json!({
        "kind": "family", "ref": study_id, "title": format!("Mesh family \u{b7} {name}"), "rows": rows, "more": 0,
        "buttons": [], "builds": builds,
    }))
}

/// Before counting (reads only): None when the study has no started family proposal (its end saves nothing);
/// Some(made here exactly) otherwise.
pub(in crate::units) async fn foreseen(
    conn: &mut sqlx::PgConnection,
    study: &str,
) -> R<Option<bool>> {
    let fam = proposals(conn, study).await?;
    let Some(p) = fam.iter().rev().find(|p| p.status == "started") else {
        return Ok(None);
    };
    let Some(pay) = pay_of(&p.payload) else {
        return Ok(Some(false));
    };
    let Ok(sid) = uuid::Uuid::parse_str(&p.session_id) else {
        return Ok(Some(false));
    };
    let numbers: Vec<i32> = pay
        .plan
        .iter()
        .flat_map(|(_, t)| t.iter().filter_map(|n| i32::try_from(*n).ok()))
        .collect();
    if pay.plan.iter().flat_map(|(_, t)| t).count() != numbers.len() {
        return Ok(Some(false));
    }
    let rows = sqlx::query(
        "SELECT number, status, facts::text AS facts, job_id IS NULL AS no_job FROM part_builds \
         WHERE part_builds.session_id = $1 AND part_builds.number = ANY($2)",
    )
    .bind(sid)
    .bind(&numbers)
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    // (a job of the part the ledger has not taken in yet: its sync, which every ledger read runs, may give it a
    // member's reserved row and that row the job's status - Python's)
    let unsynced: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM simulation_jobs WHERE simulation_jobs.dispatch_payload ->> 'session_id' = $1 \
         AND NOT EXISTS (SELECT 1 FROM part_builds WHERE part_builds.job_id = simulation_jobs.id))",
    )
    .bind(sid.hyphenated().to_string())
    .fetch_one(&mut *conn)
    .await
    .map_err(col)?;
    if unsynced && !numbers.is_empty() {
        return Ok(Some(false));
    }
    let mut by_number = std::collections::HashMap::new();
    for r in &rows {
        if !r.try_get::<bool, _>("no_job").map_err(col)? {
            return Ok(Some(false));
        }
        let facts = match r.try_get::<Option<String>, _>("facts").map_err(col)? {
            None => Value::Null,
            Some(raw) => match crate::stored_json::loads_for_ports(raw.as_bytes()) {
                Some(v) if plain(&v) => v,
                _ => return Ok(Some(false)),
            },
        };
        let status: String = r.try_get("status").map_err(col)?;
        by_number.insert(
            i64::from(r.try_get::<i32, _>("number").map_err(col)?),
            json!({"status": status, "facts": facts}),
        );
    }
    let members = members(&pay, |n| by_number.get(&n).cloned());
    if members.iter().any(writes_version) {
        return Ok(Some(false));
    }
    Ok(Some(family_card(study, &pay, &members, &json!({})).is_ok()))
}

/// `finish_family(study_id)` and versions' hook past it (`emit_card` in the chat of the study's last family proposal),
/// for a family foreseen as made here; Err where it raises (logged by the hook), or for a member whose version is
/// written (Python's: reached only unforeseen).
pub(in crate::units) async fn finish(study: &str) -> R<()> {
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let fam = proposals(&mut conn, study).await?;
    drop(conn);
    let Some(p) = fam.iter().rev().find(|p| p.status == "started") else {
        return Ok(());
    };
    let pay = pay_of(&p.payload).ok_or("a family payload of a shape only Python reads")?;
    let sid = uuid::Uuid::parse_str(&p.session_id).map_err(|e| e.to_string())?;
    // `_build(session_id, n)` for each try: the ledger read (its sync), the build of that number (no try, no read)
    let built = if pay.plan.iter().any(|(_, t)| !t.is_empty()) {
        crate::units::build_ledger_record::builds(sid).await?
    } else {
        Vec::new()
    };
    let members = members(&pay, |n| {
        built
            .iter()
            .find(|b| b.get("number").and_then(Value::as_i64) == Some(n))
            .cloned()
    });
    if members.iter().any(writes_version) {
        return Err("a family member's version would be written: Python's, not made here".into());
    }
    let saved: Vec<Value> = members
        .iter()
        .filter(|m| m.saved_before)
        .map(|m| json!(m.role))
        .collect();
    let mut written = pay.pay.clone();
    written.insert("saved".into(), Value::Array(saved));
    sqlx::query(
        "UPDATE version_proposals SET status = 'done', updated_at = $2, payload = $3::jsonb \
         WHERE version_proposals.id = $1",
    )
    .bind(&p.id)
    .bind(chrono::Utc::now())
    .bind(crate::stored_json::dumps(&Value::Object(written)))
    .execute(pool()?)
    .await
    .map_err(col)?;
    let card = family_card(study, &pay, &members, &names(sid).await)?;
    let Some(last) = fam.last() else {
        return Ok(());
    };
    eprintln!("versions: family {study} finished here, its card put up");
    crate::units::projects::cancel_read::job_cancel::job_end::followup::emit_card(
        &last.session_id,
        card,
    )
    .await;
    Ok(())
}

/// `_names(session_id)` (`build_slots.anames`): the part's builds as the picker names them, `{}` when they cannot be
/// read (the ledger synced on the way, as `alist_builds` syncs it).
async fn names(sid: uuid::Uuid) -> Value {
    let read = async {
        let rows = crate::units::build_ledger_record::builds(sid).await?;
        let rows = crate::units::build_ledger_record::placed(sid, rows).await?;
        build_slots_rs::port::picker_names(Value::Array(rows), None)
    };
    read.await.unwrap_or_else(|e| {
        eprintln!("build names: the builds were not read - session={sid}: {e}");
        json!({})
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_payload_is_read_as_finish_family_reads_it() {
        let pay = pay_of(&json!({"name": "Fam", "set": "Fam set", "saved": ["coarse"], "plan": [
            {"role": "coarse", "build": 7, "earlier": [3, 0, 5]}, {"role": "fine", "build": null}]}))
        .expect("a family's payload");
        assert_eq!(
            pay.plan,
            vec![
                ("coarse".to_owned(), vec![7, 5, 3]),
                ("fine".to_owned(), vec![])
            ]
        );
        assert_eq!(pay.saved, vec!["coarse".to_owned()]);
        assert!(pay_of(&json!({"name": "Fam", "set": 3, "plan": []})).is_none());
        assert!(
            pay_of(&json!({"name": "Fam", "set": "S", "plan": [{"role": "a", "build": "7"}]}))
                .is_none()
        );
    }

    #[test]
    fn a_member_stands_by_its_newest_delivered_try() {
        let pay = pay_of(&json!({"name": "F", "set": "S", "plan": [{"role": "coarse", "build": 9, "earlier": [4]}]}))
            .expect("a family's payload");
        let got = members(&pay, |n| {
            Some(json!({"status": if n == 4 { "passed" } else { "not_delivered" }}))
        });
        assert_eq!(got[0].build, Some(4));
        let got = members(&pay, |_| None);
        assert_eq!(got[0].build, Some(9));
        assert!(got[0].build_obj.is_none());
    }

    #[test]
    fn int_of_a_float_is_written_as_python_writes_it() {
        assert_eq!(int_text(3.9).ok(), Some("3".to_owned()));
        assert_eq!(int_text(-0.5).ok(), Some("0".to_owned()));
        assert_eq!(
            int_text(1e20).ok(),
            Some("100000000000000000000".to_owned())
        );
        assert!(int_text(f64::NAN).is_err());
    }
}
