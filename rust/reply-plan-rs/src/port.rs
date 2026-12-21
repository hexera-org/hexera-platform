//! The Rust port of `src/meshpipeline/agents/intake/reply_plan.py`: the plan as the chat is told it - its numbers as they
//! stand now, the engine and elements the user's model makes, and what the part check settled.

#![forbid(unsafe_code)]

use std::sync::LazyLock;
use turn_rs::port::{at, at_or, number, py_int, py_str, text_at};

use engine_text_rs::port::{compile, translate};
use fancy_regex::Regex;
use patch_names_rs::port::casefold;
use plan_words_rs::port::{plan_element_words, plan_engine_words, tetrahedra_words};
use reply_did_rs::port::{each, is_mapping, or_empty, own_dict};
use reply_guard_rs::port::is_internal;
use reply_rules_rs::port::dumps;
use said_kind_rs::port::{Words, fold};
use serde_json::{Map, Value, json};
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::truthy;

const ENGINE_NOT_CHOSEN: &str = concat!(
    "not chosen yet: the app picks it from the part check once the check is done and confirmed, ",
    "and the plan card names it then - say that; never name an engine before the card does",
);
const CHECK_PLANNING: &str = "done and confirmed by the user; the plan is being made now";
const CHECK_PLANNED: &str = "done and confirmed by the user; the plan card is on screen";
const PLAN_UPDATING: &str = concat!(
    "being worked out now - the plan card says it is updating for what they typed and shows no ",
    "count yet",
);
const PLAN_NOT_COSTED: &str = "could not be worked out; the run works its count out when it starts";
const BRICK_SIZE_LATER: &str = concat!(
    "worked out from the part when the run starts (the hexahedra are not sized by the tetrahedral ",
    "plan)",
);
const ENGINE_BEING_READ: &str = concat!(
    "being read from the user's words into their model now - the plan card shows the engine and ",
    "the elements in a moment; say that, and never name tetrahedra or any element as the plan ",
    "meanwhile",
);
const DEFAULT_NOT_PLAN: &str = concat!(
    "the default tetrahedral costing, made before the user's words were read into their model - it ",
    "may not be this plan (their words may ask for hexahedra or shells); never say it as the plan",
);
const ONE_SOLID: &str = "a solid (its elements are the plan's: plan.element)";
const STAGE_TETS: &str = "a solid (tetrahedra)";
const HEX_WORDS: &str = concat!(
    "\\b(?:hex(?:a|es)?(?![- ",
    "]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\\w*|bits?|holes?|pockets?|bosses|boss|recess\\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\\b)|hexahedr\\w*|bricks?(?![- ",
    "]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\\w*|bits?|holes?|pockets?|bosses|boss|recess\\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\\b)|chexa|c3d(?:8|20|27)\\w*)\\b",
);
/// `TET_ONLY`: the tetrahedral costing's own figures.
const TET_ONLY: [&str; 10] = [
    "elements",
    "elements_at_least",
    "elements_before_this_message",
    "element_order",
    "element",
    "time",
    "finest_mm",
    "finest_where",
    "coarsest_mm",
    "parts_mm",
];
const NESTED: [&str; 2] = ["last_worked_out_plan", "before_this_message"];
const CONFIRMED: &str = "GEOMETRY CHECK (confirmed by the user):";
const HEX_ASKED: &str = "a solid, hex asked";
const STRUCTURAL: &str = "structural analysis (FEA)";

macro_rules! rx {
    ($name:ident, $pattern:expr) => {
        static $name: LazyLock<Regex> = LazyLock::new(|| compile(&translate($pattern, false)));
    };
}
rx!(BODIES, r"\b(\d+) bodies\.");
rx!(JOINED, r"Parts connected: (bonded|contact|not joined)");
rx!(SIZE, r"Part size: ([\d.]+ x [\d.]+ x [\d.]+ mm)");
rx!(CLEAN, r"Clean check: ([^.]*)");
static HEX: LazyLock<Words> = LazyLock::new(|| Words::new(HEX_WORDS));
static PLATES: LazyLock<Words> = LazyLock::new(|| Words::new(r"\bshell|mid-?surface|\bplate"));
static NOT_ALL_TETS: LazyLock<Words> = LazyLock::new(|| Words::new(r"brick|\bhex|plate|shell"));

/// `rx.search(text)`'s first group.
fn first<'a>(rx: &Regex, text: &'a str) -> Option<&'a str> {
    let found = rx.captures(text).ok().flatten()?;
    found.get(1).map(|g| g.as_str())
}

fn strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}'))
}

/// `int(v)` as the bindings carry it.
fn whole(v: &Value) -> Result<Value, String> {
    let n = py_int(v)?;
    Ok(i64::try_from(&n).map_or_else(|_| json!({ "$int": n.to_string() }), |n| json!(n)))
}

/// `dict(v) if isinstance(v, Mapping) else {}`.
fn mapping(v: Value) -> Result<Map<String, Value>, String> {
    if is_mapping(&v) {
        own_dict(&v)
    } else {
        Ok(Map::new())
    }
}

/// `v in (None, "", [], {})`.
fn nothing(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::String(s) => s.is_empty(),
        Value::Array(a) => a.is_empty(),
        Value::Object(m) => m.is_empty(),
        _ => false,
    }
}

/// `v.items()`, the key `without` left out.
fn items_but(v: &Value, without: &str) -> Result<Map<String, Value>, String> {
    let v = or_empty(v.clone());
    if !is_mapping(&v) {
        let kind = ground_plane_rs::port::type_name(&v);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute 'items'"
        ));
    }
    let mut out = own_dict(&v)?;
    out.shift_remove(without);
    Ok(out)
}

/// Port of `part_check_of`: what the part check settled, from the stage's stored record, in fields.
pub fn part_check_of(
    conversation: Value,
    each_part: Option<Value>,
) -> Result<Option<Value>, String> {
    let mut decl = String::new();
    for m in each(&conversation)?.into_iter().rev() {
        if is_internal(m.clone())? {
            let said = text_at(&m, "content")?;
            if strip(&said).starts_with(CONFIRMED) {
                decl = said;
                break;
            }
        }
    }
    let Some((_, body)) = decl.split_once(':') else {
        return Ok(None);
    };
    let body = strip(body);
    let each_part = each_part.unwrap_or_default();
    let mut out = json!({ "confirmed": true });
    let what_for = if body.starts_with("a solid part for structural analysis") {
        STRUCTURAL
    } else if body.starts_with("the thermal model") {
        "electronics cooling (thermal)"
    } else if body.contains("the fluid flows through it") {
        "a flow through the part (CFD)"
    } else if body.contains("the fluid flows around it") {
        "a flow around the part (CFD)"
    } else {
        ""
    };
    if !what_for.is_empty() {
        out["for"] = json!(what_for);
    }
    if let Some(n) = first(&BODIES, body) {
        out["bodies"] = whole(&json!(n))?;
    }
    if is_mapping(&each_part) && truthy(&at(&each_part, "how_parts_are_joined")?) {
        out["parts_joined"] =
            json!("as each_part.how_parts_are_joined says (ties, not shared nodes)");
    } else if let Some(joined) = first(&JOINED, body) {
        out["parts_joined"] = json!(match joined {
            "bonded" => "bonded where they touch (shared nodes)",
            "contact" => "contact where they touch (each part meshed on its own)",
            _ => "not joined - the parts do not touch",
        });
    }
    if let Some(size) = first(&SIZE, body) {
        out["size"] = json!(size);
    }
    let meshed_as = if truthy(&each_part) {
        "each part as the user set it (each_part)"
    } else if body.contains("Meshed as: shell where thin") {
        "shell where thin, solid where thick"
    } else if body.contains("Meshed as: a shell") {
        "a shell (mid-surface, plate elements)"
    } else if what_for == STRUCTURAL {
        STAGE_TETS
    } else {
        ""
    };
    if !meshed_as.is_empty() {
        out["meshed_as"] = json!(meshed_as);
    }
    if let Some(clean) = first(&CLEAN, body) {
        out["clean_check"] = json!(strip(clean));
    }
    Ok(Some(out))
}

/// Port of `plan_now`: the plan as it stands now, for the reply.
pub fn plan_now(
    view: Option<Value>,
    plan: Option<Value>,
    set_now: bool,
    cost: String,
) -> Result<Value, String> {
    let pending = if cost == "could not be worked out" {
        PLAN_NOT_COSTED
    } else {
        PLAN_UPDATING
    };
    let current = cost == "current";
    let held = mapping(at(&or_empty(view.unwrap_or_default()), "cost")?)?;
    let field = |m: &Map<String, Value>, key: &str| m.get(key).cloned().unwrap_or_default();
    let after = mapping(field(&held, "after"))?;
    let p = mapping(field(&after, "plan"))?;
    let before = mapping(field(&held, "before"))?;
    let elements = field(&after, "elements");
    if truthy(&elements) || !p.is_empty() {
        let mut out = Map::new();
        if truthy(&elements) {
            let floor = truthy(&field(&held, "floor"));
            let name = if floor {
                "elements_at_least"
            } else {
                "elements"
            };
            out.insert(name.into(), whole(&elements)?);
        }
        for (key, name) in [
            ("base_mm", "size_mm"),
            ("finest_mm", "finest_mm"),
            ("finest_where", "finest_where"),
            ("edges_mm", "edges_mm"),
            ("element", "element"),
            ("from_you", "set_by_the_user"),
            ("not_applied", "not_matched_by_any_setting"),
            ("sizes_mm", "sizes_mm"),
        ] {
            let v = field(&p, key);
            if !nothing(&v) {
                out.insert(name.into(), v);
            }
        }
        let earlier = field(&before, "elements");
        if truthy(&earlier) {
            out.insert("elements_before_this_message".into(), whole(&earlier)?);
        }
        if !current {
            // the cost on the view is an older reading's: never said as the plan now
            out.shift_remove("elements_before_this_message");
            return Ok(
                json!({ "last_worked_out_plan": out, "with_their_newest_requirement": pending }),
            );
        }
        out.insert(
            "planned".into(),
            json!("with the user's requirements so far - the plan the card shows"),
        );
        return Ok(Value::Object(out));
    }
    let mut first = plan_numbers(plan)?;
    if truthy(&first) && !truthy(&at(&first, "not_known_yet")?) && (set_now || !current) {
        if let Some(m) = first.as_object_mut() {
            m.shift_remove("planned");
        }
        return Ok(if set_now {
            json!({ "before_this_message": first, "with_this_message": pending })
        } else {
            json!({ "last_worked_out_plan": first, "with_their_newest_requirement": pending })
        });
    }
    Ok(first)
}

/// Port of `with_card_engine`: the loose-surface meshing told for the card's engine alone.
pub fn with_card_engine(part: Option<Value>, card: Option<Value>) -> Result<Value, String> {
    let mut out = own_dict(&or_empty(part.unwrap_or_default()))?;
    let card = or_empty(card.unwrap_or_default());
    let engine = text_at(&card, "engine")?;
    let mostly = out
        .get("mostly_loose_surfaces")
        .cloned()
        .unwrap_or_default();
    if !is_mapping(&mostly) || engine.is_empty() || engine == ENGINE_NOT_CHOSEN {
        return Ok(Value::Object(out));
    }
    let line = text_at(&card, "checked_line")?;
    let how = "how_it_is_meshed_for_flow_around_it";
    let mut mostly = items_but(&mostly, how)?;
    if !line.is_empty() {
        let key = format!("with {engine} (the plan card's engine)");
        mostly.insert(how.into(), json!({ key: line }));
    }
    out.insert("mostly_loose_surfaces".into(), Value::Object(mostly));
    Ok(Value::Object(out))
}

/// The tetrahedral costing's own figures, taken out of a plan.
fn take_tets(p: &mut Map<String, Value>) -> Map<String, Value> {
    let mut tet = Map::new();
    for k in TET_ONLY {
        if let Some(v) = p.shift_remove(k) {
            tet.insert(k.into(), v);
        }
    }
    tet
}

/// A plan with `one` done to each nested plan it holds, or to itself; whether it held any.
fn told(
    plan: Map<String, Value>,
    one: impl Fn(Map<String, Value>) -> Result<Map<String, Value>, String>,
) -> Result<(Map<String, Value>, bool), String> {
    let nested: Vec<&str> = NESTED
        .into_iter()
        .filter(|k| plan.get(*k).is_some_and(is_mapping))
        .collect();
    if nested.is_empty() {
        return Ok((one(plan)?, false));
    }
    let mut plan = plan;
    for k in nested {
        let inner = own_dict(&plan.get(k).cloned().unwrap_or_default())?;
        plan.insert(k.into(), Value::Object(one(inner)?));
    }
    Ok((plan, true))
}

/// Port of `with_model_engine`: the plan as the card says it for a model of bricks or of shells and solids.
pub fn with_model_engine(plan: Option<Value>, model: Option<Value>) -> Result<Value, String> {
    let plan = own_dict(&or_empty(plan.unwrap_or_default()))?;
    let model = or_empty(model.unwrap_or_default());
    let mut kinds = Vec::new();
    for k in each(&at(&model, "kinds")?)? {
        match k {
            Value::String(k) => kinds.push(k),
            other => {
                let kind = ground_plane_rs::port::type_name(&other);
                return Err(format!("TypeError: a treatment of type {kind} is no word"));
            }
        }
    }
    let engine = plan_engine_words(Some(kinds.clone()))?;
    if engine.is_empty() {
        let reading = truthy(&at(&model, "reading")?);
        return Ok(Value::Object(if reading {
            while_read(plan)?
        } else {
            plan
        }));
    }
    let hex = kinds.iter().any(|k| k == "solid_hex");
    let element = plan_element_words(Some(kinds))?;
    let what = if hex {
        "hexahedra"
    } else {
        "shells and solids"
    };
    let mut sizes = Vec::new();
    for (_, v) in items_but(&at(&model, "sizes")?, "\u{0}")? {
        if truthy(&v) {
            sizes.push(number(&v)?);
        }
    }
    sizes.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let whole_mm = at(&model, "whole_mm")?;
    let one = |mut p: Map<String, Value>| -> Result<Map<String, Value>, String> {
        let mut tet = take_tets(&mut p);
        p.insert("engine".into(), json!(engine));
        p.insert("element".into(), json!(element));
        let quotes = p
            .get("not_matched_by_any_setting")
            .cloned()
            .unwrap_or_default();
        let (mut mine, mut rest) = (Vec::new(), Vec::new());
        for q in each(&quotes)? {
            let q = py_str(&q)?;
            let words = if hex { &HEX } else { &PLATES };
            if words.found(&fold(&q)) {
                mine.push(q)
            } else {
                rest.push(q)
            }
        }
        if !mine.is_empty() {
            if rest.is_empty() {
                p.shift_remove("not_matched_by_any_setting");
            } else {
                p.insert("not_matched_by_any_setting".into(), json!(rest));
            }
            let this = format!(
                "these words ARE applied: the user's model (the 'Your model' card) makes these parts {what}, which {}",
                concat!(
                    "is the plan's engine - the notes' reading matched them to no setting of its own, which does not ",
                    "mean they are left out"
                )
            );
            p.insert(
                "applied_by_your_model".into(),
                json!({ "quotes": mine, "what_this_is": this }),
            );
        }
        if hex {
            let by_them = p.get("set_by_the_user").cloned().unwrap_or_default();
            let typed = each(&by_them)?.iter().any(|w| w == "sizes");
            if let (Some(least), Some(most)) = (sizes.first(), sizes.last()) {
                p.insert("size_mm".into(), json!(most));
                if least < most {
                    p.insert("finest_mm".into(), json!(least));
                }
            } else if truthy(&whole_mm) {
                p.insert("size_mm".into(), json!(number(&whole_mm)?));
            } else if !typed {
                tet.insert(
                    "size_mm".into(),
                    p.shift_remove("size_mm").unwrap_or_default(),
                );
                p.insert("size".into(), json!(BRICK_SIZE_LATER));
            }
        }
        tet.retain(|_, v| !nothing(v));
        if !tet.is_empty() {
            let this = format!(
                "the tetrahedral costing the part check made - NOT this plan: the user's model makes these parts of {}",
                format_args!(
                    "{what}, so this count, element and these default sizes do not apply; never say them as the plan"
                )
            );
            tet.insert("what_this_is".into(), json!(this));
            p.insert(
                "tetrahedral_costing_not_this_plan".into(),
                Value::Object(tet),
            );
        }
        Ok(p)
    };
    let (mut out, nested) = told(plan, one)?;
    if nested {
        out.entry("engine").or_insert_with(|| json!(engine));
        out.entry("element").or_insert_with(|| json!(element));
    }
    Ok(Value::Object(out))
}

/// `_while_read`: the plan while the user's words are read into their model for the first time.
fn while_read(plan: Map<String, Value>) -> Result<Map<String, Value>, String> {
    let one = |mut p: Map<String, Value>| {
        let mut tet = take_tets(&mut p);
        p.insert("engine_and_elements".into(), json!(ENGINE_BEING_READ));
        if !tet.is_empty() {
            tet.insert("what_this_is".into(), json!(DEFAULT_NOT_PLAN));
            p.insert(
                "tetrahedral_costing_not_this_plan".into(),
                Value::Object(tet),
            );
        }
        Ok(p)
    };
    Ok(told(plan, one)?.0)
}

/// Port of `plan_numbers`: the plan's own numbers, as the reply may say them.
pub fn plan_numbers(plan: Option<Value>) -> Result<Value, String> {
    let plan = own_dict(&or_empty(plan.unwrap_or_default()))?;
    let mut out = Map::new();
    for k in [
        "coarsest_mm",
        "parts_mm",
        "finest_mm",
        "finest_where",
        "elements",
        "time",
        "element_order",
    ] {
        if let Some(v) = plan.get(k).filter(|v| truthy(v)) {
            out.insert(k.into(), v.clone());
        }
    }
    if let Some(order) = out.get("element_order") {
        // an order past any machine integer has no words of its own
        let order = i64::try_from(py_int(order)?).unwrap_or(0);
        out.insert("element".into(), json!(tetrahedra_words(order)?));
    }
    if !out.is_empty() {
        out.insert(
            "planned".into(),
            json!("by the part check, before the user's own requirements"),
        );
    } else if let Some(why) = plan.get("why").filter(|w| truthy(w)) {
        out.insert("not_known_yet".into(), json!(py_str(why)?));
    }
    Ok(Value::Object(out))
}

/// `_plan_element`: the element the plan holds, wherever `plan_now` put it.
fn plan_element(plan: &Value) -> Result<String, String> {
    if !is_mapping(plan) {
        return Ok(String::new());
    }
    let mut held = vec![plan.clone()];
    for k in NESTED {
        held.push(at(plan, k)?);
    }
    for p in held.iter().filter(|p| is_mapping(p)) {
        let element = at(p, "element")?;
        if truthy(&element) {
            return py_str(&element);
        }
    }
    Ok(String::new())
}

/// `_plan_reading`: whether the plan's engine and elements are still being read from the user's words.
fn plan_reading(plan: &Value) -> Result<bool, String> {
    if !is_mapping(plan) {
        return Ok(false);
    }
    let mut held = vec![plan.clone()];
    for k in NESTED {
        held.push(at(plan, k)?);
    }
    for p in held.iter().filter(|p| is_mapping(p)) {
        if at(p, "engine_and_elements")? == ENGINE_BEING_READ {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `one_story`: a part's treatment never says another element than the plan.
pub fn one_story(b: Value) -> Result<Value, String> {
    let mut out = own_dict(&b)?;
    let plan = out.get("plan").cloned().unwrap_or_default();
    let mut part = mapping(out.get("part").cloned().unwrap_or_default())?;
    let element = plan_element(&plan)?;
    let one_solid = |check: &Value| -> Result<Value, String> {
        let mut check = own_dict(check)?;
        check.insert("meshed_as".into(), json!(ONE_SOLID));
        Ok(Value::Object(check))
    };
    let check = part.get("part_check").cloned().unwrap_or_default();
    if is_mapping(&check)
        && at(&check, "meshed_as")? == STAGE_TETS
        && (plan_reading(&plan)? || NOT_ALL_TETS.found(&fold(&element)))
    {
        part.insert("part_check".into(), one_solid(&check)?);
        out.insert("part".into(), Value::Object(part.clone()));
    }
    let every = part.get("each_part").cloned().unwrap_or_default();
    if !is_mapping(&every) || element.is_empty() {
        return Ok(Value::Object(out));
    }
    let said = casefold(&element);
    let bricks = said.contains("hex") || said.contains("brick");
    let mut rows = Vec::new();
    let mut plain_solid = true;
    for row in each(&at(&every, "each_part")?)? {
        let mut row = own_dict(&row)?;
        if !bricks && row.get("meshed_as").is_some_and(|m| m == HEX_ASKED) {
            row.insert("meshed_as".into(), json!(ONE_SOLID));
        }
        rows.push(Value::Object(row));
    }
    for row in &rows {
        plain_solid = plain_solid && text_at(row, "meshed_as")?.starts_with("a solid");
    }
    if plain_solid
        && !truthy(&at(&every, "joins")?)
        && !truthy(&at(&every, "parts_with_none_said")?)
    {
        part.shift_remove("each_part");
        let check = part.get("part_check").cloned().unwrap_or_default();
        if is_mapping(&check) && text_at(&check, "meshed_as")?.starts_with("each part") {
            part.insert("part_check".into(), one_solid(&check)?);
        }
    } else {
        let mut every = own_dict(&every)?;
        every.insert("each_part".into(), Value::Array(rows));
        part.insert("each_part".into(), Value::Object(every));
    }
    out.insert("part".into(), Value::Object(part));
    Ok(Value::Object(out))
}

/// Port of `model_engine_block`: what the intake loop is told when the user's model makes bricks, or shells and solids.
pub fn model_engine_block(model: Option<Value>) -> Result<String, String> {
    let plan = with_model_engine(Some(json!({})), model)?;
    if truthy(&at(&plan, "engine_and_elements")?) {
        return Ok(format!(
            "\n\n## THE PLAN'S ENGINE AND ELEMENTS: {ENGINE_BEING_READ}. The FEA notes' 'quadratic 10-node {}",
            concat!(
                "tetrahedra' and the request's element order are the default for an all-tetrahedral part, not ",
                "necessarily this plan.\n"
            )
        ));
    }
    if !truthy(&at(&plan, "engine")?) {
        return Ok(String::new());
    }
    let mut said = own_dict(&plan)?;
    said.retain(|k, _| {
        matches!(
            k.as_str(),
            "engine" | "element" | "size_mm" | "finest_mm" | "size"
        )
    });
    Ok(format!(
        "\n\n## THE PLAN'S ENGINE AND ELEMENTS (the user's model, as the plan card names them): {}{}",
        dumps(&Value::Object(said))?,
        concat!(
            ". This is what the plan builds: say this engine and these elements. The FEA notes' 'quadratic 10-node ",
            "tetrahedra' - and the request's 'second-order 10-node elements (element_order 2)' - are the default ",
            "for an all-tetrahedral part, not this plan; a tetrahedral count or element is never this plan's; a ",
            "checklist line saying the hex or shell words were 'not applied' means no setting of the notes' ",
            "reading matched them - the user's model applies them.\n"
        )
    ))
}

/// Port of `plan_card_block`: the plan card on screen and the part check's state, for the intake loop.
pub fn plan_card_block(card: Option<Value>, check: Option<Value>) -> Result<String, String> {
    let said = Value::Object(items_but(&card.unwrap_or_default(), "rule")?);
    let check = check.unwrap_or_default();
    if !truthy(&at(&said, "engine")?) && !truthy(&check) {
        return Ok(String::new());
    }
    let state = Value::Object(items_but(&check, "rule")?);
    let state = if truthy(&state) {
        format!(". THE PART CHECK: {}", dumps(&state)?)
    } else {
        String::new()
    };
    Ok(format!(
        "\n\n## THE PLAN CARD ON SCREEN (CHAT-N11): {}{state}{}",
        dumps(&said)?,
        concat!(
            ". Asked which engine or mesher, name the card's engine and give why from these lines; never another ",
            "mesher, never reasons from general knowledge about one.\n"
        )
    ))
}

/// Port of `moved_on_plain`: the true line when the model cannot answer a message the check moved on from.
pub fn moved_on_plain(card: Value, state: Value) -> Result<String, String> {
    let s = str_at(&state, "state")?;
    let engine = str_at(&card, "engine")?;
    let head = if s == CHECK_PLANNED || s == CHECK_PLANNING {
        "The part check is done and confirmed"
    } else {
        "The part check is done"
    };
    if engine.is_empty() || engine == ENGINE_NOT_CHOSEN {
        return Ok(format!(
            "{head}; the plan is being made now, and the card will name the engine."
        ));
    }
    let why = str_at(&card, "checked_line")?;
    let why = why.trim_end_matches('.');
    let mut rest = why.chars();
    let why = rest
        .next()
        .map(|c| format!(": {}{}", lower(&c.to_string()), rest.as_str()));
    Ok(format!(
        "{head}. The plan on the card uses {engine}{}.",
        why.unwrap_or_default()
    ))
}

/// `str((v or {}).get(key) or "")`.
fn str_at(v: &Value, key: &str) -> Result<String, String> {
    vocabulary_rs::port::str_or_empty(&at_or(v, key)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bricks_keep_the_tetrahedral_costing_apart() {
        let plan = json!({ "size_mm": 4.0, "elements": 1000, "not_matched_by_any_setting": ["hex mesh", "nice"] });
        let got =
            with_model_engine(Some(plan.clone()), Some(json!({ "kinds": ["solid_hex"] }))).unwrap();
        assert_eq!(got["not_matched_by_any_setting"], json!(["nice"]));
        assert_eq!(got["applied_by_your_model"]["quotes"], json!(["hex mesh"]));
        assert_eq!(got["tetrahedral_costing_not_this_plan"]["elements"], 1000);
        assert_eq!(got["tetrahedral_costing_not_this_plan"]["size_mm"], 4.0);
        assert_eq!(got["size"], BRICK_SIZE_LATER);
        assert_eq!(with_model_engine(Some(plan.clone()), None).unwrap(), plan);
    }

    #[test]
    fn an_older_costing_is_never_the_plan_now() {
        let view = json!({ "cost": { "after": { "elements": 5, "plan": { "base_mm": 1.0 } }, "before": { "elements": 9 } } });
        let now = plan_now(Some(view.clone()), None, false, "current".into()).unwrap();
        assert_eq!(now["elements_before_this_message"], 9);
        let later = plan_now(Some(view), None, false, "x".into()).unwrap();
        assert_eq!(
            later["last_worked_out_plan"],
            json!({ "elements": 5, "size_mm": 1.0 })
        );
    }

    #[test]
    fn the_part_check_is_told_in_fields() {
        let said = format!(
            "{CONFIRMED} a solid part for structural analysis (FEA). 3 bodies. Clean check: clean ."
        );
        let got = part_check_of(json!([{ "content": said }]), None)
            .unwrap()
            .unwrap();
        assert_eq!(
            got,
            json!({ "confirmed": true, "for": STRUCTURAL, "bodies": 3, "meshed_as": STAGE_TETS, "clean_check": "clean" })
        );
    }

    #[test]
    fn the_line_after_the_check_moved_on_names_the_cards_engine() {
        let card = json!({ "engine": "hex core", "checked_line": "It meshes this." });
        let said = moved_on_plain(card, json!({ "state": CHECK_PLANNED })).unwrap();
        assert_eq!(
            said,
            "The part check is done and confirmed. The plan on the card uses hex core: it meshes this."
        );
    }
}
