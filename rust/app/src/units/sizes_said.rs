//! The numbers the product already holds about a mesh before it runs, for the units that say them (the plan step's
//! reply, units/owed_reply.rs; the plan card a reload draws, units/chat_history.rs): `fea_check.planned_sizes(sid)` -
//! the check through its time box (`read_check`, `naming_requested`, `geometry_progress.read_progress`, the clock), the
//! bodies' treatments (`plan_cost.mix_of`: `model_spec.for_run`, `body_ids`) and the plans the check's sizing kept
//! (`fea_check._kept_plans`) - and `plan_cost.shell_planned(sid)` with nothing typed (`shell_check.plan_inputs_of`).
//! Every decision is a gated port's: rust/size-reads-rs (application/size_reads.py: `boxed_facts`, the check's facts
//! through its time box; `mix_in`), rust/sizes-said-rs (application/sizes_said.py: `planned_sizes_of`) and
//! rust/shell-plan-count-rs (application/shell_plan_count.py: `shell_count`);
//! this file reads, as Python reads, in Python's order and only what Python reads. Reads only: a document only Python's
//! `json.loads` reads, or a value the port refuses (a sizing's parts holding NaN, ints past 2**53 in the shell count),
//! is `Fail::Python`, for the caller to hand the request over before counting. (Added by agent AF.)

use serde_json::{Value, json};
use turn_rs::port::{at, equal, is_mapping};
use vocabulary_rs::port::truthy;

use super::model_card::{self, Doc, F, Fail, check_key, port};

/// `engines/fea_plan_options.PLANS_FILE`, `shell_check.PLAN_FILE`, model_spec.ROUTE_FLOW.
const PLANS_FILE: &str = "fea_plans.json";
const SHELL_PLAN_FILE: &str = "shell/plan_inputs.json";
const ROUTE_FLOW: &str = "flow";

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `json.loads(get_bytes(...))` where only `ObjectNotFound` is None (`read_check`, `naming_requested`): another failure
/// raises.
async fn raising(sid: &str, name: &str) -> F<Value> {
    match model_card::doc(&check_key(sid, name)).await? {
        Doc::Missing => Ok(Value::Null),
        Doc::Raises => Err(Fail::Raised(format!("{name}: unreadable (json.loads)"))),
        Doc::Got(v) => Ok(v),
    }
}

/// A stored dict where any failure, or what is no dict, is None (`read_progress`, `_kept_plans`, `plan_inputs_of`).
async fn dict_or_none(sid: &str, name: &str) -> F<Option<Value>> {
    Ok(match model_card::doc(&check_key(sid, name)).await? {
        Doc::Got(v) if is_mapping(&v) => Some(v),
        _ => None,
    })
}

/// `fea_check.planned_sizes(sid)`: what the product holds before the run, said as not known yet when it holds none.
pub(in crate::units) async fn planned_sizes(sid: &str) -> F<Value> {
    // the check through its time box (`size_reads.boxed_facts`: a read that raises is its {})
    let read: F<(Value, Value, Value)> = async {
        let check = raising(sid, "scout.json").await?;
        let requested = raising(sid, "naming.json").await?;
        let progress = dict_or_none(sid, "progress.json")
            .await?
            .unwrap_or_else(|| json!({}));
        Ok((check, requested, progress))
    }
    .await;
    let facts = match read {
        Ok((check, requested, progress)) => port(size_reads_rs::port::boxed_facts(
            check,
            requested,
            progress,
            Some(now()),
        ))?,
        Err(Fail::Raised(_)) => json!({}),
        Err(python) => return Err(python),
    };
    // the bodies' treatments and the kept plans, read (as `planned_sizes_of` reads them) only for a sizing that sized
    let sized = at(&facts, "fea_plan")
        .and_then(|p| at(&p, "sized"))
        .is_ok_and(|s| truthy(&s));
    let (mix, plans) = if sized {
        let mix = mix_of(sid).await?;
        let plans = dict_or_none(sid, PLANS_FILE)
            .await?
            .unwrap_or_else(|| json!({}));
        (mix, plans)
    } else {
        (Value::Null, json!({}))
    };
    port(sizes_said_rs::port::planned_sizes_of(
        Some(facts),
        mix,
        plans,
    ))
}

/// `model_spec.for_run(sid)` with no run state: the reading with the user's edits on top, None when it says nothing;
/// any exception None (logged).
pub(in crate::units) async fn for_run(sid: &str) -> F<Value> {
    let got: F<Value> = async {
        let record = model_card::load(sid).await?;
        if !truthy(&record) {
            return Ok(Value::Null);
        }
        let facts = model_card::facts(sid).await?;
        let spec = port(model_spec_view_rs::port::spec_of(record.clone(), facts))?;
        if equal(&port(at(&record, "route"))?, &json!(ROUTE_FLOW)) {
            return Ok(
                port(model_spec_view_rs::port::for_flow_run(Some(spec)))?.unwrap_or_default()
            );
        }
        let said = port(spec_card_rs::port::said_anything(Some(spec.clone())))?;
        Ok(if said { spec } else { Value::Null })
    }
    .await;
    match got {
        Err(Fail::Raised(e)) => {
            eprintln!("model spec: not handed to the run ({e}) - session={sid}");
            Ok(Value::Null)
        }
        got => got,
    }
}

/// `model_spec.body_ids(sid)`: the part's body ids as measured, [] when not measured or not read.
async fn body_ids(sid: &str) -> F<Value> {
    let ids = match model_card::facts(sid).await {
        Ok(facts) => port(model_spec_view_rs::port::_ids(facts)),
        Err(e) => Err(e),
    };
    match ids {
        Ok(ids) => Ok(json!(ids)),
        Err(Fail::Raised(_)) => Ok(json!([])),
        Err(python) => Err(python),
    }
}

/// `plan_cost.mix_of(sid)`: the bodies' treatments when the spec the run obeys shells some and keeps one solid; None
/// otherwise. The body ids are read only for a spec that asks a shell, as `mix_of` reads them.
pub(in crate::units) async fn mix_of(sid: &str) -> F<Value> {
    let spec = for_run(sid).await?;
    let shell = spec_card_rs::port::mesh_as((!spec.is_null()).then(|| spec.clone()));
    let ids = if shell.is_ok_and(|m| m == "shell") {
        body_ids(sid).await?
    } else {
        json!([])
    };
    Ok(port(size_reads_rs::port::mix_in(sid.to_owned(), spec, ids))?.unwrap_or_default())
}

/// `plan_cost.shell_planned(sid)`: the shell plan's own count with nothing typed, None when its inputs are not kept.
pub(in crate::units) async fn shell_planned(sid: &str) -> F<Option<Value>> {
    let inputs = dict_or_none(sid, SHELL_PLAN_FILE)
        .await?
        .unwrap_or_default();
    port(shell_plan_count_rs::port::shell_count(
        sid.to_owned(),
        inputs,
        None,
        None,
    ))
}
