//! The Rust port of `src/meshpipeline/contracts/mesh_purpose.py` (NODE-4).

#![forbid(unsafe_code)]

use serde_json::Value;

/// The entry count of a Python `Mapping` as the recording encodes it: a plain object, or the
/// `$object` (a dict whose keys look like a marker) and `$dict` (non-string keys) markers.
/// Every other one-key `$` object is a marker for a value that is not a mapping: `None`.
fn mapping_len(v: &Value) -> Option<usize> {
    let Value::Object(map) = v else { return None };
    match map.iter().next() {
        Some((k, inner)) if map.len() == 1 && k.starts_with('$') => match (k.as_str(), inner) {
            ("$object", Value::Object(m)) => Some(m.len()),
            ("$dict", Value::Array(items)) => Some(items.len()),
            _ => None,
        },
        _ => Some(map.len()),
    }
}

/// `mapping.get(name)`: the value under the string key `name`, if any.
fn get<'a>(v: &'a Value, name: &str) -> Option<&'a Value> {
    match v {
        Value::Object(map) if !(map.len() == 1 && map.keys().all(|k| k.starts_with('$'))) => {
            map.get(name)
        }
        Value::Object(map) => match map.iter().next() {
            Some((k, Value::Object(m))) if k == "$object" => m.get(name),
            Some((k, Value::Array(items))) if k == "$dict" => {
                items.iter().find_map(|kv| match kv {
                    Value::Array(p) if p.len() == 2 && p[0] == Value::String(name.to_owned()) => {
                        Some(&p[1])
                    }
                    _ => None,
                })
            }
            _ => None,
        },
        _ => None,
    }
}

/// Python truthiness of a mapping: non-empty.
fn mapping_is_truthy(v: &Value) -> bool {
    mapping_len(v).is_some_and(|n| n > 0)
}

/// `str(x or "")` compared with a plain string: only the string itself can equal it.
fn str_or_empty_is(v: Option<&Value>, s: &str) -> bool {
    matches!(v, Some(Value::String(x)) if x == s)
}

/// Port of `is_fea_mesh` (`src/meshpipeline/contracts/mesh_purpose.py:10`).
pub fn is_fea_mesh(quality: serde_json::Value) -> Result<bool, String> {
    if mapping_len(&quality).is_none() {
        return Ok(false);
    }
    let bar = get(&quality, "quality_bar");
    if str_or_empty_is(bar, "cfd") {
        return Ok(false);
    }
    if str_or_empty_is(bar, "fea") {
        return Ok(true);
    }
    Ok(get(&quality, "fea").is_some_and(mapping_is_truthy))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_bar_decides_first() {
        assert!(is_fea_mesh(json!({"quality_bar": "fea"})).unwrap());
        assert!(!is_fea_mesh(json!({"quality_bar": "cfd", "fea": {"x": 1}})).unwrap());
    }

    #[test]
    fn otherwise_a_non_empty_fea_block() {
        assert!(is_fea_mesh(json!({"fea": {"x": 1}})).unwrap());
        assert!(!is_fea_mesh(json!({"fea": {}})).unwrap());
        assert!(!is_fea_mesh(json!({"fea": [1]})).unwrap());
        assert!(is_fea_mesh(json!({"$object": {"fea": {"a": 1}}})).unwrap());
    }

    #[test]
    fn non_mappings_are_not_fea() {
        for v in [
            json!(null),
            json!("fea"),
            json!([]),
            json!({"$tuple": [1]}),
            json!({"$num": "NaN"}),
        ] {
            assert!(!is_fea_mesh(v).unwrap());
        }
    }
}
