//! The Rust port of `src/meshpipeline/application/swarm_trials.py`: a region swarm's planned trials - one brief per
//! planned region, each a rework of the base on its own copy - from the lead's state for the study.

#![forbid(unsafe_code)]

use ground_plane_rs::port::iterate;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of, py_dict};
use turn_rs::port::{at, int, py_int, py_str};
use vocabulary_rs::port::truthy;

/// `study_lead.Refused` as the bindings raise it.
fn refused(words: &str) -> String {
    format!("meshpipeline.application.study_lead.Refused: {words}")
}

/// `list(v or [])`.
fn listed(v: &Value) -> Result<Vec<Value>, String> {
    if truthy(v) {
        iterate(v)
    } else {
        Ok(Vec::new())
    }
}

/// `engineer/region_swarm.command(rework, base)` with `int(base)` already taken.
fn command(rework: &Value, base: &Value) -> Result<Value, String> {
    let mut c = vec![
        (json!("op"), json!("rework")),
        (json!("base"), json!(format!("#{}", py_int(base)?))),
        (json!("tool"), at(rework, "tool")?),
        (
            json!("where"),
            dict_value(py_dict(&Some(at(rework, "where")?))?),
        ),
    ];
    let args = at(rework, "args")?;
    if truthy(&args) {
        c.push((json!("args"), dict_value(py_dict(&Some(args))?)));
    }
    Ok(dict_value(c))
}

/// `r['name']`: the region's name, or Python's KeyError.
fn name_of(r: &Value) -> Result<Value, String> {
    items_of(r)
        .and_then(|items| {
            items
                .into_iter()
                .find_map(|(k, x)| (k.as_str() == Some("name")).then_some(x))
        })
        .ok_or_else(|| "KeyError: 'name'".to_owned())
}

/// Port of `planned_trials`.
pub fn planned_trials(meta: Value, study: Value) -> Result<Vec<Value>, String> {
    if truthy(&at(&meta, "trials_started")?) {
        return Err(refused(
            "the trials of this swarm have started already: join the kept reworks with join_reworks",
        ));
    }
    let base = at(&meta, "base")?;
    let regions = listed(&at(&meta, "regions")?)?;
    if base.is_null() || regions.is_empty() {
        return Err(refused(
            "this swarm has no planned regions; give the points",
        ));
    }
    let mut out = Vec::with_capacity(regions.len());
    for r in &regions {
        let commands = if truthy(&at(r, "tool")?) {
            vec![command(r, &base)?]
        } else {
            Vec::new()
        };
        let report = listed(&at(&study, "card_numbers")?)?;
        let number = int(&py_int(&base)?);
        let rework_of = int(&py_int(&base)?);
        // (the f-string's parts in its order: the name, the base, the note, the area)
        let (name, said) = (py_str(&name_of(r)?)?, py_str(&base)?);
        let note = at(r, "note")?;
        let note = if truthy(&note) {
            py_str(&note)?
        } else {
            String::new()
        };
        let place = py_str(&at(r, "where")?)?;
        let words = format!(
            "Region “{name}” of #{said}. {note} Try fixes in this area only, with rework_region on base #{said} where \
             {place}: every element outside it stays as it was. Report the rework that worked (tool, where, args) with \
             its numbers and seconds."
        );
        out.push(
            json!({"commands": commands, "mode": "fix", "report": report, "parent": number,
                        "rework_of": rework_of, "note": words.replace("  ", " ")}),
        );
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn one_brief_per_region() {
        let meta = json!({"base": 7, "regions": [{"name": "a", "where": {"faces": ["F7"]}, "tool": "smooth"}]});
        let got = planned_trials(meta, json!({"card_numbers": ["cells"]})).unwrap_or_default();
        assert_eq!(got.len(), 1);
        assert_eq!(got[0]["commands"][0]["base"], json!("#7"));
        assert!(planned_trials(json!({"base": 7}), json!({})).is_err());
    }
}
