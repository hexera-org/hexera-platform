//! The Rust port of `src/meshpipeline/engines/notes_question.py`: the question the notes' reader asks (its prompt,
//! its tool, its key, the answer's tool call), and the same question about a team's meshing standard.
//!
//! Lone surrogates in a str cross as turn-rs's carried stand-ins (`carry`), as user-notes-rs reads them.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;

use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use turn_rs::port::carry;
use turn_rs::port::dicts::{get_in, items_of, iterate, py_type};
use turn_rs::port::{dumps_sorted, py_str};
use user_notes_rs::port::py::subscript;
use vocabulary_rs::port::truthy;

const TOOL: &str = "mesh_requirements";
/// `MAX_CHARS`: the most of the user's words one reading is shown.
const MAX_CHARS: i64 = 24000;
/// `SOURCE`: the source the standard's text is shown to the model under.
const SOURCE: &str = "settings";

const UNITS_MM: [&str; 5] = ["mm", "cm", "m", "in", "um"];
const SIZES: [&str; 6] = [
    "global",
    "min_edge",
    "max_edge",
    "growth",
    "thickness",
    "near_wall",
];
const KINDS: [&str; 12] = [
    "quads_only",
    "triangles_only",
    "max_triangle_percent",
    "linear",
    "quadratic",
    "free_mesh",
    "no_washers",
    "structured",
    "features_strict",
    "features_low",
    "features_medium",
    "features_high",
];
const SHAPES: [&str; 5] = ["quad", "tria", "tet", "cell", "any"];
const OTHER_KINDS: [&str; 3] = ["mesh", "elsewhere", "not_mesh"];
const COUNTS: [&str; 3] = ["target", "ceiling", "floor"];
const LAYERS: [&str; 5] = [
    "count",
    "first_height",
    "total_thickness",
    "growth",
    "y_plus",
];
const LOCAL: [&str; 3] = ["size", "finer", "coarser"];
const PHYSICS: [&str; 6] = [
    "velocity",
    "length",
    "kinematic_viscosity",
    "reynolds",
    "air",
    "water",
];
/// `SPEEDS`' units, in its order.
const SPEEDS: [&str; 5] = ["m/s", "km/h", "mph", "kn", "ft/s"];
/// `MEASURES`' names, in its order.
const MEASURES: [&str; 12] = [
    "aspect_ratio",
    "warpage",
    "jacobian",
    "skew",
    "taper",
    "min_angle",
    "max_angle",
    "non_orthogonality",
    "skewness",
    "determinant",
    "min_volume",
    "orthogonal_quality",
];
const STRICTNESS: [&str; 2] = ["hard", "flexible"];
const STRICT_GROUPS: [&str; 7] = [
    "minimums", "maximums", "sizes", "quality", "angles", "counts", "all",
];
const STRICT_SIZES: [&str; 4] = ["global", "min_edge", "max_edge", "near_wall"];
const MESH_KINDS: [&str; 4] = ["shell", "solid", "cfd", "any"];

/// A control of contracts/mesh_controls that the reader's generic `controls` output carries (`read_by_reader`).
struct Control {
    key: &'static str,
    choices: &'static [&'static str],
    prompt: &'static str,
    examples: &'static [&'static str],
    subject: &'static [&'static str],
}

/// `mesh_controls.read_by_reader()`: the controls with no field of their own, in the table's order (a choice
/// control is one with choices; `subject`: the first six of its subject words, all the prompt shows).
const CONTROLS: [Control; 4] = [
    Control {
        key: "wall_elements",
        choices: &[],
        prompt: "elements THROUGH the thickness of every wall of a solid",
        examples: &[
            "at least 3 elements through the thickness",
            "4 elements through every wall",
        ],
        subject: &["wall", "walls", "thickness", "thicknesses", "thick", "part"],
    },
    Control {
        key: "file_units",
        choices: &["mm", "m"],
        prompt: "the length unit of the delivered SOLVER FILES (not the unit of the numbers in the notes)",
        examples: &[
            "export in mm",
            "write the deck in millimetres",
            "Nastran deck in metres",
        ],
        subject: &["file", "files", "deck", "decks", "export", "exports"],
    },
    Control {
        key: "cells_across",
        choices: &[],
        prompt: "CFD: cells ACROSS a passage, bore or gap",
        examples: &[
            "30 cells across the pipe",
            "at least 10 cells across the gap",
        ],
        subject: &["pipe", "pipes", "bore", "bores", "passage", "passages"],
    },
    Control {
        key: "surface_level",
        choices: &[],
        prompt: "CFD: the refinement LEVEL at the walls (snappyHexMesh's surface level: each level halves the cell)",
        examples: &["surface refinement level 3", "4 levels at the surface"],
        subject: &["wall", "walls", "surface", "surfaces", "body", "bodies"],
    },
];

/// `SYSTEM` as the module writes it, before the controls' lines are added.
const SYSTEM_HEAD: &str = r#"You read an engineer's notes about a mesh they are ordering and pick out the MESH REQUIREMENTS in them, by calling
mesh_requirements once. You only copy what they wrote into the declared fields: never invent, guess, convert or
round a number, and never add a requirement they did not write. Every entry carries a `quote`: the user's own
words for it, copied exactly (one line or phrase, as short as holds the whole requirement and all its numbers).

- stated_unit: the length unit the notes give ONCE FOR ALL their numbers ("all dimensions in inches", "units: mm"),
  else "none".
- sizes: element (or CFD cell) sizes for the WHOLE mesh.
  global = the element or cell size they want everywhere ("Global Mesh Size = 10 mm", "keep elements around 5 mm",
  "mesh at 0.2 in", "element size 3", "base cell size 20 mm", "background cells 50 mm", "cells around 5 mm",
  "Nominal element size = 5 mm", "target element size 8 mm", "average element size 4 mm").
  min_edge = the shortest element edge / smallest element or cell size allowed ("min cell size 0.5 mm"); max_edge =
  the longest / largest allowed ("max cell size 100 mm", "no cell bigger than 0.1 m", "far-field cells max 0.5 m":
  the cells far from the body are the largest). A RANGE of sizes for the whole mesh ("element size 1-2 mm", "2 to
  5 mm elements", "elements between 1 and 3 mm") is TWO entries from the same quote: min_edge the low end and
  max_edge the high end - never one global size.
  near_wall = the cell or element size AT THE WALLS / on the body's surface, for the whole mesh ("surface cells 2 mm",
  "wall cell size 1 mm", "2 mm cells on the surface"). A first LAYER height is a layer, not this.
  growth = how fast cell or element sizes may grow from one to the next through the volume ("growth rate 1.2", "cell
  size ratio at most 1.3"): unit "none". A percent is the ratio 1 + percent / 100 ("grow by no more than 25% from
  one to the next" -> 1.25). A growth or expansion ratio of the prism LAYERS is a layer, not this.
  thickness = a wall or shell thickness they state for the part ("2 mm sheet", "thickness = 1.5 mm").
  value and unit exactly as written: the unit beside the number (mm, cm, m, in for inches or ", um for microns);
  "x_global" when the number is a multiple of the global size ("0.5 x Global Size", "half the global size" -> 0.5,
  "1.5 times the element size"); "none" when no unit is written beside it. A fraction is its value ("3/8 inch" ->
  0.375, in).
  A size for ONE part, surface or region ("3 mm on the bracket", "2 mm at the holes", "finer near the weld", "refine
  around the wing to 2 mm") is NOT a size here: it is a local entry. A total element or cell COUNT is a count.
- counts: a total cell or element count. target ("about 5 million cells", "around 500k elements"), ceiling ("max 8
  million cells", "under 2M cells", "no more than 300k elements"), floor ("at least 1 million cells"). value is the
  whole number as written: "8 million" -> 8000000, "500k" -> 500000, "2.5M" -> 2500000, "1e6" -> 1000000.
- layers: the boundary layers at the walls (prism, inflation or wall layers; CFD). count ("5 prism layers" -> 5, "no
  boundary layers" -> 0); first_height ("first layer 0.02 mm", "first cell height 1e-5 m", "wall spacing 10 um"),
  value and unit as written; total_thickness (the whole stack: "layers 3 mm thick in total"); growth (how much each
  layer grows over the one under it: "layer growth 1.2", "expansion ratio 1.15", "inflation rate 1.2", "each layer
  20% thicker" -> 1.2 - unit "none"); y_plus (the y+ they aim at: "y+ around 1" -> 1, "y+ < 5" -> 5, "y+ 30-100" -> 30, the low end of a
  range) - unit "none".
- local: a size or a refinement in ONE named place, each with `where` = the place in the user's words ("the wing",
  "the inlet", "the bracket", "the holes", "the wake", "the gap between the wheels and the floor"). what: size (a
  size given: "refine around the wing to 2 mm" -> where "the wing", value 2, mm; "wake cells 10 mm" -> where "the
  wake"), finer ("finer near the inlet", "refine the wake"; value 0, unit "none"), coarser ("coarser at the outlet";
  value 0, unit "none"). The walls, the surface or the body as a whole are not one place: a size there is near_wall;
  the far field is max_edge. A number of refinement LEVELS ("4 levels at the surface") is no size: a control.
- physics: the flow's numbers, ONLY as written, so a y+ can be turned into a first layer height. velocity ("air at
  30 m/s", "60 mph", "120 km/h"; unit m/s, km/h, mph, kn, ft/s), length (the reference length: "chord 0.5 m", "car
  length 4.2 m"; a length unit), kinematic_viscosity ("nu = 1.5e-5 m2/s"; unit m2/s), reynolds ("Re = 3e6"; unit
  none), air / water (the fluid is named; value 0, unit none). The physics lines are "not_mesh" too: list them under
  other as well.
- element_kind: quads_only ("no triangles", "quad mesh only", "all quads"; also quads PREFERRED: "mostly quads",
  "quad-dominant", "use triangles where they fit better"), triangles_only ("tria mesh", "triangles only" - never words
  that only allow some triangles), max_triangle_percent ("at most 5% trias" -> value 5), linear ("first order", "linear elements", "tet4"),
  quadratic ("second order", "tet10", "mid-side nodes"), free_mesh ("free mesh", "paved mesh", "no mapped mesh",
  "unstructured quads"), no_washers ("no washers", "no rings round the holes"), structured ("washers round holes",
  "mapped mesh", "structured quads", "rings of quads round bolt holes"). The DETAIL AT FEATURES of a shell (fillets,
  bends, holes, slots, edges): features_strict ("strict", "keep every element inside the min and max length, even at
  features", "no smaller elements at holes"), features_low ("slightly finer at holes and bends", "a little more detail
  at features"), features_medium ("finer at holes and edges", "finer at fillets", "more detail at features"),
  features_high ("much finer at holes and fillets", "fine detail at every feature", "capture fillets and holes
  closely"). value 0 unless it is max_triangle_percent.
  "shell", "solid", "mid-surface" (what to mesh the part AS) is "elsewhere". A solver's element name at the head of
  a quality line ("QUAD4: skew angle > 30", "CTRIA3 min angle 20") only names the elements the limit is for (its
  shape): it asks for no element kind or order.
- limits: element QUALITY limits. measure: aspect_ratio; warpage (warp angle, degrees); jacobian (0 to 1); skew
  (degrees); taper; min_angle and max_angle (corner angles, degrees); non_orthogonality (degrees, CFD cells:
  "non-ortho under 65", "maxNonOrtho 70"); skewness (CFD cells: "max skewness 4"); determinant (CFD cell
  determinant, 0 to 1: "min determinant 0.001"); min_volume (the smallest CFD cell volume, in cubic metres: "min
  volume 1e-15"); orthogonal_quality (Fluent's orthogonal quality, 0 to 1: "orthogonal quality above 0.1").
  shape: quad, tria, tet or cell when the line names one ("Quad Max. Angle", "tria min angle", "tets", "cells"),
  else any. direction: "max" when the value must stay UNDER the target (<, at most, below, no more than),
  "min" when it must stay OVER it (>, at least, above, no less than) - as the user wrote it, even if it looks wrong.
  target: the limit. Many criteria sheets allow a few elements past the target up to an outer limit: "Warpage < 15°
  (1% between 15° and 30° is acceptable)" -> target 15, allowed_percent 1, outer 30, has_outer true. "5% of elements
  may exceed it" with no outer limit -> allowed_percent 5, has_outer false, outer 0. No allowance written ->
  allowed_percent 0, has_outer false, outer 0.
  A limit on element LENGTH ("Min. Element Length > 0.5 x Global Size") is a size (min_edge / max_edge), not a limit.
- other: every other thing they wrote, one entry per line, sentence or clause, never left out. kind "mesh": about
  the mesh but fitting no field above or control below (chordal deviation, elements across a flange, a named
  solver's own check, a quality measure not in the list, a
  preference like "quads preferred" or "hex-dominant", a vague wish like "good quality mesh" or "resolve the
  boundary layer well").
  "elsewhere": ONLY shell or solid (what to mesh the part as). "not_mesh": loads, supports, materials, the
  analysis, the flow's physics (velocity, fluid, Reynolds number, turbulence model, wall functions, inlet and outlet
  conditions), the solver or file format the mesh is for ("mesh for Fluent", "OpenFOAM format": the export is chosen
  at download), the units or numbering of the files ("write it in mm", "node ids from 100001"), a time or cost limit,
  what to do with their files or data ("delete my CAD after"), greetings, thanks, "use your defaults", headings, a yes or a verdict on what was proposed ("looks
  good", "the rest is right", "yes that's right"), anything that asks nothing of the mesh.
- strictness: how strict the user says a limit is, one entry per sentence or clause that says it. strictness "flexible"
  when the words make it a target they can live without in places ("we're flexible around the minimum of 5 mm",
  "roughly", "where possible", "ok to go below in places", "not a hard minimum", "prefer", "aim for", "these are
  guidelines"); "hard" when they make it a gate ("must", "never", "no element under", "strictly", "hard limit", "at all
  costs"). target: what it is about - ONE limit (global, min_edge, max_edge, near_wall, a quality measure from the
  limits list, or count), or a group: minimums (every lower bound), maximums (every upper bound), sizes, quality
  (every quality limit), angles, counts, all (everything the notes limit). The quote is the user's own words for it,
  with its number when they gave one. Only how strict a limit is: "flexible hose", "hard anodised", "a hard material"
  are no strictness. "Around", "about" or "aim for" on a value of theirs makes that value flexible: give its own
  limit as the target. The quote is the user's own words - never the lines around their notes. The same sentence may also give
  the limit itself: list it in its own field too. A later sentence refines an earlier one: list both, in the order
  written.
- applies_to: which kinds of mesh the words speak to - shell, solid, cfd, or any. whole: the list as a whole (a
  structural quality list - warpage, quad and tria angles, Jacobian, element lengths - is shell and solid, its global
  size too; one of cells, y+, prism layers, non-orthogonality is cfd; a note of one or two asks is any). lines: only
  the lines that speak to other kinds than the whole list does ("export in mm", "at most 2 million cells or elements"
  -> any), each with its quote.
When the notes give the SAME thing twice ("5 layers. Actually 10 layers."), list BOTH entries, in the order written:
the LATEST one is kept (the user changed their mind).
A number the user names as the one being REPLACED ("3 prism layers instead of 8", "3 layers, not 8", "2 mm rather
than 5 mm") is not a request: list only the value they ask for (3, 3, 2).
An empty note, or one with no mesh requirement: empty lists (other still lists what was written)."#;

/// The controls' lead `SYSTEM +=` adds before `mesh_controls.prompt_lines()`.
const CONTROLS_LEAD: &str = concat!(
    "\n- controls: a setting from this list, each with its key, the user's number (`value`, 0 for a choice) or ",
    "choice (`choice`, \"\" for a number), the unit written beside it, `where` (\"\" for the whole mesh - also ",
    "when the words only name what the setting is about: \"through each wall\", \"across the pipe\", ",
    "\"everywhere\"; else the ONE place in the user's words, \"the left flange\"), `strict` (true only when ",
    "they say it must hold) and the quote:\n"
);

/// `mesh_controls.prompt_lines()`: the reader's instructions for `controls`, generated from the table.
fn prompt_lines() -> String {
    let line = |c: &Control| {
        let what = if c.choices.is_empty() {
            "the number in `value`".to_owned()
        } else {
            format!("one of {} in `choice`", c.choices.join(", "))
        };
        let own = if c.subject.is_empty() {
            String::new()
        } else {
            format!(
                " `where` stays \"\" when the words only name its own subject ({}, \"each\", \"every\", \
                 \"everywhere\"): that is the whole mesh.",
                c.subject.join(", ")
            )
        };
        format!(
            "  key \"{}\": {}; {what} (\"{}\").{own}",
            c.key,
            c.prompt,
            c.examples.join("\", \"")
        )
    };
    CONTROLS.iter().map(line).collect::<Vec<_>>().join("\n")
}

/// `SYSTEM`: what the model is told.
fn system() -> String {
    [SYSTEM_HEAD, CONTROLS_LEAD, &prompt_lines()].concat()
}

fn strings(xs: &[&str]) -> Value {
    json!(xs)
}

/// An enum of strings: `{"type": "string", "enum": [...]}`.
fn one_of(xs: &[&str]) -> Value {
    json!({"type": "string", "enum": xs})
}

/// One `{"type": "array", "items": {"type": "object", "additionalProperties": False, ...}}` of the tool.
fn rows(required: &[&str], properties: Value) -> Value {
    json!({"type": "array", "items": {
        "type": "object", "additionalProperties": false, "required": strings(required),
        "properties": properties}})
}

/// Port of `tool`: the reader's one tool, its fields declared.
pub fn tool() -> Result<Value, String> {
    let q = json!({"type": "string", "description": "the user's own words for this entry, copied exactly"});
    let number = json!({"type": "number"});
    let units_none = one_of(&[&UNITS_MM[..], &["none"]].concat());
    let size_units = one_of(&[&UNITS_MM[..], &["x_global", "none"]].concat());
    let physics_units = one_of(&[&UNITS_MM[..], &SPEEDS[..], &["m2/s", "none"]].concat());
    let targets: Vec<&str> = [
        &STRICT_SIZES[..],
        &MEASURES[..],
        &["count"],
        &STRICT_GROUPS[..],
    ]
    .concat();
    let keys: Vec<&str> = CONTROLS.iter().map(|c| c.key).collect();
    let choices: BTreeSet<&str> = std::iter::once("")
        .chain(CONTROLS.iter().flat_map(|c| c.choices.iter().copied()))
        .collect();
    let choices: Vec<&str> = choices.into_iter().collect();
    let what_value_quote = ["what", "value", "quote"];
    let what_value_unit_quote = ["what", "value", "unit", "quote"];
    Ok(json!({"type": "function", "function": {
    "name": TOOL,
    "description": "The mesh requirements written in the user's notes, each with the quote it was read from.",
    "parameters": {
        "type": "object", "additionalProperties": false,
        "required": ["stated_unit", "sizes", "counts", "layers", "local", "physics", "element_kind", "limits",
                     "other", "controls", "strictness", "applies_to"],
        "properties": {
            "stated_unit": units_none,
            "sizes": rows(&what_value_unit_quote, json!({
                "what": one_of(&SIZES), "value": number, "unit": size_units, "quote": q})),
            "counts": rows(&what_value_quote, json!({"what": one_of(&COUNTS), "value": number, "quote": q})),
            "layers": rows(&what_value_unit_quote, json!({
                "what": one_of(&LAYERS), "value": number, "unit": units_none, "quote": q})),
            "physics": rows(&what_value_unit_quote, json!({
                "what": one_of(&PHYSICS), "value": number, "unit": physics_units, "quote": q})),
            "local": rows(&["where", "what", "value", "unit", "quote"], json!({
                "where": {"type": "string"}, "what": one_of(&LOCAL), "value": number, "unit": units_none,
                "quote": q})),
            "element_kind": rows(&what_value_quote, json!({
                "what": one_of(&KINDS), "value": number, "quote": q})),
            "limits": rows(&["measure", "shape", "direction", "target", "allowed_percent", "outer", "has_outer",
                             "quote"], json!({
                "measure": one_of(&MEASURES), "shape": one_of(&SHAPES), "direction": one_of(&["max", "min"]),
                "target": number, "allowed_percent": number, "outer": number,
                "has_outer": {"type": "boolean"}, "quote": q})),
            "other": rows(&["quote", "kind"], json!({"quote": q, "kind": one_of(&OTHER_KINDS)})),
            "controls": rows(&["key", "value", "choice", "unit", "where", "strict", "quote"], json!({
                "key": one_of(&keys), "value": number, "choice": one_of(&choices), "unit": units_none,
                "where": {"type": "string"}, "strict": {"type": "boolean"}, "quote": q})),
            "strictness": rows(&["target", "strictness", "quote"], json!({
                "target": one_of(&targets), "strictness": one_of(&STRICTNESS), "quote": q})),
            "applies_to": {
                "type": "object", "additionalProperties": false, "required": ["whole", "lines"],
                "properties": {
                    "whole": {"type": "array", "items": one_of(&MESH_KINDS)},
                    "lines": rows(&["kinds", "quote"], json!({
                        "kinds": {"type": "array", "items": one_of(&MESH_KINDS)}, "quote": q}))}},
        }}}}))
}

/// `messages_for(state, route=route)` without pictures, for `state["user_notes"]` as the bindings send them: the
/// system prompt, then the notes block and the route as one compact JSON text with sorted keys.
fn messages_for(user_notes: Value, route: &str) -> Result<Vec<Value>, String> {
    let notes = user_notes_rs::port::own_notes(user_notes)?;
    let block =
        user_notes_rs::port::prompt_block(Value::Array(notes), TOOL.to_owned(), Some(MAX_CHARS))?;
    let block = carry::unlone(block)?;
    // json.dumps({"mesh_for": route, "user_notes": block}, sort_keys=True, separators=(",", ":"))
    let pairs = [("mesh_for", json!(route)), ("user_notes", block)]
        .iter()
        .map(|(k, v)| {
            Ok(format!(
                "{}:{}",
                dumps_sorted(&json!(k), false)?,
                dumps_sorted(v, false)?
            ))
        })
        .collect::<Result<Vec<_>, String>>()?;
    let text = format!("{{{}}}", pairs.join(","));
    Ok(vec![
        json!({"role": "system", "content": system()}),
        json!({"role": "user", "content": text}),
    ])
}

/// Port of `_choice`: the tool forced by its name.
pub fn _choice(t: Value) -> Result<Value, String> {
    let name = subscript(&subscript(&t, &json!("function"))?, &json!("name"))?;
    Ok(json!({"type": "function", "function": {"name": name}}))
}

/// Port of `_key`: the first 16 hex digits of the SHA-256 of `json.dumps({"m": messages, "t": t}, sort_keys=True)`.
pub fn _key(messages: Value, t: Value) -> Result<String, String> {
    let _call = carry::call();
    let shown = carry::unlone(json!({"m": messages, "t": t})).map_err(carry::out_err)?;
    let text = dumps_sorted(&shown, false).map_err(carry::out_err)?;
    let digest = Sha256::digest(text.as_bytes());
    Ok(digest.iter().take(8).map(|b| format!("{b:02x}")).collect())
}

/// Port of `messages`: the question about a standard - the notes' own, the standard the one note, no route.
pub fn messages(text: Value) -> Result<Vec<Value>, String> {
    let _call = carry::call();
    // `_state(text)`: the text as str (a str already), shown as a note of the settings' own
    messages_for(json!([{"text": text, "source": SOURCE}]), "")
}

/// Port of `key_of`: the key of the question about these words.
pub fn key_of(text: Value) -> Result<String, String> {
    _key(Value::Array(messages(text)?), tool()?)
}

/// Python's `str.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(display_names_rs::port::py_space)
}

/// `str(v or "")`.
fn text_or_empty(v: &Value) -> Result<String, String> {
    if truthy(v) {
        py_str(v)
    } else {
        Ok(String::new())
    }
}

/// Port of `kept_reading`: the answer kept with the standard when it answers this question, else None.
pub fn kept_reading(std: Option<Value>, text: Option<Value>) -> Result<Option<Value>, String> {
    let _call = carry::call();
    let got = (|| {
        let std = std.map(carry::unlone).transpose()?.unwrap_or(Value::Null);
        let text = text
            .map(carry::unlone)
            .transpose()?
            .filter(|t| !t.is_null());
        let reading = get_in(&std, "reading")?;
        let t = match text {
            Some(t) => py_str(&t)?,
            None => text_or_empty(&get_in(&std, "text")?)?,
        };
        let t = strip(&t);
        let Some(fields) = items_of(&reading) else {
            return Ok(None);
        };
        let field = |name: &str| {
            fields
                .iter()
                .find(|(k, _)| k.as_str() == Some(name))
                .map_or(Value::Null, |(_, v)| v.clone())
        };
        let Value::String(arguments) = field("arguments") else {
            return Ok(None);
        };
        if t.is_empty() {
            return Ok(None);
        }
        let asked = key_of(carry::relone(json!(t)))?;
        Ok((text_or_empty(&field("key"))? == asked).then(|| carry::relone(json!(arguments))))
    })();
    got.map_err(carry::out_err)
}

/// Port of `answer_of`: the `mesh_requirements` call's arguments (`str(arguments or "")`), None without one.
pub fn answer_of(calls: Value) -> Result<Option<Value>, String> {
    let _call = carry::call();
    let got = (|| {
        // `[SimpleNamespace(**c) for c in calls]`: every call is read before any is looked at
        let calls = carry::unlone(calls)?;
        let each = iterate(&calls)
            .ok_or_else(|| format!("TypeError: '{}' object is not iterable", py_type(&calls)))?;
        let mut read = Vec::new();
        for c in each {
            let fields = items_of(&c).ok_or_else(|| {
                format!(
                    "TypeError: types.SimpleNamespace() argument after ** must be a mapping, not {}",
                    py_type(&c)
                )
            })?;
            if fields.iter().any(|(k, _)| !k.is_string()) {
                return Err("TypeError: keywords must be strings".to_owned());
            }
            read.push(fields);
        }
        for fields in read {
            let field = |name: &str| {
                fields
                    .iter()
                    .find(|(k, _)| k.as_str() == Some(name))
                    .map(|(_, v)| v.clone())
            };
            if field("name").is_some_and(|n| n == json!(TOOL)) {
                let arguments = text_or_empty(&field("arguments").unwrap_or(Value::Null))?;
                return Ok(Some(carry::relone(json!(arguments))));
            }
        }
        Ok(None)
    })();
    got.map_err(carry::out_err)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_forced_choice_names_the_tool() {
        let t = tool().unwrap();
        assert_eq!(_choice(t).unwrap()["function"]["name"], json!(TOOL));
    }

    #[test]
    fn a_choice_without_a_function_is_a_key_error() {
        assert_eq!(_choice(json!({})).unwrap_err(), "KeyError: 'function'");
    }

    #[test]
    fn the_controls_choices_are_sorted_with_the_empty_one_first() {
        let t = tool().unwrap();
        let p = &t["function"]["parameters"]["properties"]["controls"]["items"]["properties"]["choice"]
            ["enum"];
        assert_eq!(p, &json!(["", "m", "mm"]));
    }

    #[test]
    fn a_key_is_sixteen_hex_digits() {
        let k = key_of(json!("Global element size 10 mm")).unwrap();
        assert_eq!(k.len(), 16);
        assert!(k.chars().all(|c| c.is_ascii_hexdigit()));
    }

    #[test]
    fn no_reading_kept_without_words() {
        let std = json!({"text": "  ", "reading": {"key": "x", "arguments": "{}"}});
        assert_eq!(kept_reading(Some(std), None).unwrap(), None);
    }

    #[test]
    fn a_call_of_another_tool_is_no_answer() {
        let calls = json!([{"name": "set_mesh", "arguments": "{}"}]);
        assert_eq!(answer_of(calls).unwrap(), None);
    }
}
