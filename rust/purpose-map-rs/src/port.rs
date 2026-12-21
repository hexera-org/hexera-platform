//! The Rust port of `src/meshpipeline/application/purpose_map.py`: which way a job goes - a flow (CFD), the part's own
//! strength (FEA) or electronics cooling - from the user's words, the one question when they do not say, and whether the
//! part is meshed as a shell or a solid. The reading classes cross as their fields (`*_data`).

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use flow_kind_rs::port::{hits, topology_of_words};
use ground_plane_rs::port::{dict, iterate, type_name};
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Map, Value, json};
use unit_clarification_rs::port::lower;
use vocabulary_rs::port::{str_or_empty, truthy};

const FLOW_ROUTE: &str = "flow";
const FEA_ROUTE: &str = "fea";
const ELECTRONICS_ROUTE: &str = "electronics";
const ASK_THERMAL: &str = "thermal";
const ASK_DOMAIN: &str = "domain";
/// `QUESTIONS`: each purpose question, by what is unclear.
const QUESTIONS: [(&str, &str); 2] = [
    (
        ASK_THERMAL,
        concat!(
            "Is this about cooling something with air or liquid, or about heat moving ",
            "through a solid part?"
        ),
    ),
    (
        ASK_DOMAIN,
        concat!(
            "Is this about a fluid flowing through or around the part (CFD), or about the ",
            "part's own strength, stress or vibration (FEA)?"
        ),
    ),
];
/// `ANALYSES`: each FEA analysis, its button's label and whether it is meshed as itself yet.
const ANALYSES: [(&str, &str, bool); 7] = [
    ("static", "Static stress", true),
    ("modal", "Vibration (modal)", true),
    ("buckling", "Buckling", true),
    ("thermal", "Thermal or thermal stress", false),
    ("nonlinear", "Nonlinear or contact", false),
    ("impact", "Impact or crash", false),
    ("fatigue", "Fatigue", false),
];
const ANALYSIS_QUESTION: &str = "What will you analyze?";
/// `SET_ANALYSES`: what a kept analysis means: its route, its flow kind and its plain line.
const SET_ANALYSES: [(&str, &str, &str, &str); 4] = [
    ("fea", FEA_ROUTE, "", "This is FEA: structural analysis."),
    (
        "external_cfd",
        FLOW_ROUTE,
        "external",
        "This is CFD: external flow around it.",
    ),
    (
        "internal_cfd",
        FLOW_ROUTE,
        "internal",
        "This is CFD: internal flow through it.",
    ),
    ("cfd", FLOW_ROUTE, "", "This is CFD."),
];
const ANALYSIS_SET: &str = "analysis_set";
/// Beside `ANALYSIS_SET`: Opus read a route it does not mesh.
const OPUS_OFF: &str = "opus_off";
/// Beside `OPUS_OFF`: the 2D case Opus read.
const DIMENSIONALITY_SET: &str = "dimensionality_set";
const TWO_D: &str = "2D";
const FEA_HOLD: &str = "checking your part. It goes on by itself once the check is done; anything it needs from you is asked here.";
const FEA_SOLID_HOLD: &str = "checking your part.";
const HEAT_IN_SOLID_NOTE: &str = concat!(
    "Heat moving through a solid part is coming soon. For now it is meshed as for ",
    "static stress: the same solid mesh, with every face named."
);

// The patterns below are the original's own text (rust/purpose-map-rs is checked against it by its recording).
const FEA: &str = concat!(
    r"\bfea\b|\bfem\b|finite[- ]element|\bstructur|\bstress|\bstrain|\bdeform|\bdeflect|\bdisplacement|",
    r"\bbuckl|\bfatigue|\bmodal\b|\bmode shapes?\b|natural freq|\beigen|\bresonan|\bvibrat|\bcrash|",
    r"\bimpact\b|\bdrop[- ]test|\bvon[- ]?mises|\byield|\bbreak|\bbroken\b|\bcrack|\bfractur|\bfail|",
    r"\bstrength\b|\bstrong\b|\bstiff|\bload(s|ed|ing)?\b|\bbend|\btorsion|\btorque\b|\btensile\b|",
    r"\bcompressi|\bpreload|\bweld|safety factor|factor of safety|\babaqus\b|\bnastran\b|\bcalculix\b|",
    r"\bls-?dyna\b|\boptistruct\b|code[_ ]aster|\bmechanical\b|\bsolid mechanics\b|\bburst|\bsurviv|",
    r"\bwithstand|\bshock\b|harmonic response|\bcreep\b|\bplastic(ity)?\b|\belastic|\bcontact (analysis|",
    r"pressure)|\btopology optimi[sz]|\b\d+(\.\d+)?\s?k?n\b|\bsag\b|how much (load|weight|force)|\bhold \d|",
    r"\bthick enough\b|\bsol ?1\d\d\b|\bcrashworth|\bfemap\b|\bcquad4?\b|\bctria3?\b|\bpshell\b|",
    r"\bmid-?surfaces?\b|\bplate model|\bshell (mesh|model|elements?)\b|\bshell ?(181|63|281)\b|",
    r"\bplate[- ]elements?\b|\bmid-?planes?\b|\bthin[- ]shell model"
);
const FLOW: &str = concat!(
    r"\bcfd\b|\bfluid\b(?![- ]structure)|\bflow|\bairflow|\baero|\bdrag\b|\blift\b|\bdownforce|\bwind\b|",
    r"pressure (drop|loss)|\bhead loss|\bturbulen|\bopenfoam\b|\bfluent\b|star-?ccm|\bcfx\b|\bvelocity|",
    r"\b\d+\s?(m/s|km/h|mph)|\bmach\b|\breynolds|\by\+|\byplus|boundary layer|\binlet|\boutlet|\bnozzle|",
    r"\bduct\b|\bmanifold|\bwater\b|\bgas\b|\bcombust|\bmixing\b|\bwake\b|\bswirl|\bhydrodynamic|\bcavitat|",
    r"\bimpeller|\bventilat|\bhvac\b|\bslosh|\bwind tunnel|\bair (move|moves|around|over|through)|",
    r"goes in .* out|\bblood\b|\bk-?(omega|epsilon)\b|\bpolyhedral\b"
);
const HEAT: &str = concat!(
    r"\bthermal|\bheat|\bhot\b|\bwarm|\btemperature|\bcool|\boverheat|\bconduct|\bconvect|junction temp|",
    r"\bdissipat|\bconjugate\b|\bcht\b|\bthermo|\bflotherm|\bicepak|\becxml\b"
);
const COOLING: &str = concat!(
    r"\bcool|\bheat ?sinks?\b|\bfans?\b|\bchips?\b|\bpcbs?\b|circuit board|\bboards?\b|\belectronic|",
    r"\benclosure|\bcpus?\b|\bgpus?\b|\bprocessor|\bserver|\brack\b|power (module|electronics)|\binverter|",
    r"\bleds?\b|junction temp|thermal management|\becxml\b|\bflotherm|\bicepak|6sigma|\bconjugate\b|\bcht\b|",
    r"\bconvect|\b\d+(\.\d+)?\s?w\b|\bairflow"
);
const SOLID_HEAT: &str = concat!(
    r"\bconduct|thermal[- ]?(stress|strain|expansion|fatigue|structural|mechanical|deformation)|",
    r"thermo[- ]?(mechanical|elastic|structural)|temperature (rise |field |distribution )?(in|inside|of|",
    r"within|through|across) (the |this |a )?(part|solid|block|body|wall|bracket|disc|disk|plate|component|",
    r"beam|shaft)|heat (moving |flowing |going |travel\w* )?(through|in|inside|into) (the |this |a )?(solid|",
    r"part|wall|block|body)|\bin (the|this) solid\b|\bsolid part\b|\bexpansion"
);
const FLOW_AS_LOAD: &str = concat!(
    r"(stress|strain|deform\w*|displacement|deflect\w*|break\w*|crack\w*)\s+(\w+\s+){0,2}(from|due to|",
    r"caused by|because of|under)\s+(the\s+)?(pressure|flow|water|air|wind|fluid)|pressure load|",
    r"\bload\w* on the walls"
);
const PART_WORDS_FEA: &str = concat!(
    r"\b(the|this|that|a|an|each|every|one|pipe|tube|duct|elbow|hose|u|return|\d+\s?(°|deg\w*|",
    r"degree))[- ]bends?\b|\bwelded\b|\bshock (absorber|tube|wave)s?\b|\bcompressib\w*|",
    r"\bcompression (fitting|ratio|stroke)|\btorque converter|\bstiffen(er|ers|ed)\b|\b(full|part|",
    r"partial) load\b|\bbreak(er|ers|water|out|through)\b|\bfail[- ]?safe\b|\b(un)?structured (hex |hexa |",
    r"tet |poly )?(mesh|grid)|\bplastic\b(?! ?(ity|deformation|strain|analysis|zone|hinge|collapse))|",
    r"\bmechanical (seal|pump|fan|room|ventilation|draft)s?\b"
);
const PART_WORDS_FLOW: &str = concat!(
    r"\b(nozzle|duct|manifold|inlet|outlet|impeller)s?\b|\bwater (tank|pump|heater|jacket|bottle|meter)s?\b|",
    r"\bgas (turbine|spring|tank|cylinder|bottle|meter|strut)s?\b|\bwind (turbine|tower)s?\b|\blift (bracket|",
    r"arm|lug|gate|cylinder|truck|table)s?\b|\baero(space|plane|nautic\w*)\b|\bventilated (disc|disk|brake|",
    r"rotor)s?\b|\bfluid[- ](filled|power|line|coupling)s?\b|\bwater\b|\bgas\b"
);
const NAMES_CFD: &str =
    r"\bcfd\b|\bopenfoam\b|\bfluent\b|star-?ccm|\bcfx\b|\bflow (analysis|simulation|study)\b";
const COUPLED: &str =
    r"fluid[- ]structure|\bfsi\b|\bflutter|aero[- ]?elastic|multiphysics|\bstorm\b";
const SHELL_WORDS: &str = concat!(
    r"\bshells?\b(?![- ]and[- ]tube)(?! side)|\bshelled\b|\b2-?d\b(?! (drawing|sketch|plane|axisym|section|",
    r"profile))|\bmid[- ]?surfaces?\b|\bmid[- ]?planes?\b|\bplate[- ](model|elements?|mesh)\b|\bfemap shell|",
    r"\bcquad4?\b|\bctria3?\b|\bpshell\b|\bshell ?(181|63|281|93|208|209)\b|\bs4r?\b|",
    r"\bs3r?\b(?=\s*(elements?\b|/\s*s4|,\s*s4|\s+(and|or)\s+s4))|\b(mesh\w*|model\w*|ideali[sz]\w*|",
    r"represent\w*|treat\w*)\b(\s+[\w-]+){0,3}?\s+(as|with|using|by|into)\s+(\w+\s+)?plates\b|",
    r"\bsheet[- ]metal shell|\bthin[- ]shell"
);
const SOLID_WORDS: &str = concat!(
    r"\bsolid\b(?! (mechanics|part\b))(?!works)|\bsolid (mesh|model|elements?)\b|\b3-?d (mesh|elements?|",
    r"tets?|tetra\w*|hex\w*|bricks?|solid)\b|\btets?\b|\btetra(s|hedral?|hedra|hedrons?)?\b|\b(?:hex(?:a|",
    r"es)?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|",
    r"caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|",
    r"houses?|buildings?|paving|pavers?|cores?)\b)|hexahedr\w*|bricks?(?![- ]?(?:nuts?|bolts?|heads?|keys?|",
    r"sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|",
    r"bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|chexa|",
    r"c3d(?:8|20|27)\w*)\b|\bc3d\d+\w*\b|\bctetra\b|\bsolid ?18[57]\b"
);
const NEGATED: &str = concat!(
    r"\b(no|not|without|never|don'?t|do not|instead of|rather than|avoid)\b(\s+\w+){0,3}?\s+(shells?|2-?d|",
    r"mid-?surfaces?|plates?|solids?|3-?d|tets?|tetra\w*|\b(?:hex(?:a|es)?(?![- ]?(?:nuts?|bolts?|heads?|",
    r"keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|",
    r"pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|",
    r"cores?)\b)|hexahedr\w*|bricks?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|",
    r"shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|",
    r"work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|chexa|c3d(?:8|20|27)\w*)\b)\b"
);
const CLAUSES: &str = r"[.;,:\n()]|\s-\s|\b(?:and|but|while|with|whereas|then)\b";
const KEEP_SOLID: &str = concat!(
    r"\b(keep|keeps|kept|keeping|leave|leaves|left|leaving|stay|stays|stayed|staying|remain|remains|",
    r"remaining|retain|retains|retained|retaining)\b|\b(thick|thicker|thickest|chunky|bulky|massive|",
    r"stocky)\b|\b(the rest|everything else|all (the )?others?|all other|otherwise|elsewhere|",
    r"anything else)\b|\b(except|apart from|other than|excluding|save for)\b|\b(can'?t|cannot|can not|",
    r"could ?n[o']t|unable|impossible|not possible|too)\b"
);
const BODY_NOUNS: &str = concat!(
    r"\b(plates?|base|baseplate|bottom|top|lid|blocks?|brackets?|bolts?|screws?|fasteners?|nuts?|washers?|",
    r"inserts?|bosses|boss|lugs?|hubs?|shafts?|pins?|frames?|fittings?|flanges?|ribs?|cores?|castings?|",
    r"mounts?|housings?|regions?|areas?|sections?|features?|corners?|joints?|welds?|beams?|struts?|posts?|",
    r"columns?|rails?|spacers?|standoffs?|brackets?|interfaces?|clamps?)\b"
);
const CANNOT_BE_SHELL: &str = concat!(
    r"\b(can'?t|cannot|can not|could ?n[o']t|won'?t|",
    r"will not)\s+(be\s+)?(made\s+)?(into\s+)?(an?\s+)?(shell\w*|mid-?surface\w*|plates?)\b"
);
const MODEL_WORDS: &str = concat!(
    r"\bcbush|\brbe[23]\b|\bspc\b|\bgrav\b|\bgravity\b|\b\d+(\.\d+)?\s?g\b|\bbolts? as\b|\bsprings?\b|",
    r"\bclamp|\bfixed (at|on|here|there|support)|\bsupports?\b|\bconstrain|\bboundary conditions?\b"
);
const NAMES_FEA: &str = concat!(
    r"\bfea\b|\bfem\b|finite[- ]element|\bstructural\b|natural frequenc|\bmode shapes?\b|\bvon[- ]?mises\b|",
    r"safety factor|factor of safety|\bnastran\b|\babaqus\b|\bcalculix\b|\bls-?dyna\b|\boptistruct\b|",
    r"\bfemap\b|\b(static|stress|strain|modal|vibration|buckling|fatigue|crash|impact|drop[- ]test|",
    r"thermal[- ]stress)\s+(analysis|analyses|study|simulation|run|check|test|case|job)\b"
);
const NAMES_FLOW: &str = concat!(
    r"\bcfd\b|\bairflow\b|\baerodynamics?\b|\bdrag\b|\bdownforce\b|pressure (drop|loss)|\bopenfoam\b|",
    r"\bfluent\b|star-?ccm|\bcfx\b|\b(?:fluid|air|water|gas)\s+flows?\b|\bflows? (through|around|over|",
    r"past)\b|\b(flow|aero\w*|fluid|cooling)\s+(analysis|analyses|study|simulation|run|case|job)\b"
);
const ASKS: &str = r"^\s*(?:how|what|whats|what's|why|which|is|are|does|do|should|would|when|where|explain|tell me)\b";
/// `_ANALYSIS_RX`: which analysis the words name, most specific first.
const ANALYSIS_BUCKLING: &str = r"\bbuckl";
const ANALYSIS_MODAL: &str = r"\bmodal\b|\bvibrat|natural freq|\bmode shapes?\b|\beigen|\bresonan|harmonic response|\bsol ?103\b";
const ANALYSIS_FATIGUE: &str = r"\bfatigue|\bendurance";
const ANALYSIS_IMPACT: &str =
    r"\bimpact|\bcrash|\bdrop[- ]?test|\bexplicit\b|\bls-?dyna\b|\bshock\b";
const ANALYSIS_NONLINEAR: &str = r"non-?linear|\bcontact\b|\bplastic|hyperelastic|\bpreload";
const ANALYSIS_THERMAL: &str = r"\bthermal|\bheat|\btemperature|\bconduct|\bthermo";
const ANALYSIS_STATIC: &str = concat!(
    r"\bstatic|\bstress|\bstrength|\bstrong\b|\bdeflect|\bdeform|\bdisplacement|\bload|\bstiff|\bbreak|",
    r"\byield|von[- ]?mises|safety factor|\bbend|\btorque|\bburst|\bstrain|\btensile"
);

/// A pattern of this module, compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

// ------------------------------------------------------------------------------------------------
// the words

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// A text as the rules read it: its words single-spaced, and the same folded for the patterns.
struct Said {
    text: String,
    folded: String,
}

impl Said {
    fn new(text: &str) -> Self {
        let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
        let text = words.join(" ");
        Self {
            folded: fold(&text),
            text,
        }
    }

    fn hits(&self, rx: &Words) -> Vec<String> {
        hits(rx, &self.text, &self.folded)
    }

    fn has(&self, rx: &Words) -> bool {
        rx.found(&self.folded)
    }

    /// `_question_words`: `rx`'s hits less those inside a part's name.
    fn question_words(&self, rx: &Words, part_words: &Words) -> Vec<String> {
        let names = part_words.spans(&self.folded);
        let starts = rx.spans(&self.folded);
        let inside = |at: usize| names.iter().any(|(a, b)| *a <= at && at < *b);
        let kept = self.hits(rx).into_iter().zip(starts);
        kept.filter(|(_, (at, _))| !inside(*at))
            .map(|(hit, _)| hit)
            .collect()
    }
}

/// `analysis_of` a text.
fn analysis(text: &str) -> &'static str {
    let folded = fold(text);
    let named = [
        ("buckling", rx!(ANALYSIS_BUCKLING)),
        ("modal", rx!(ANALYSIS_MODAL)),
        ("fatigue", rx!(ANALYSIS_FATIGUE)),
        ("impact", rx!(ANALYSIS_IMPACT)),
        ("nonlinear", rx!(ANALYSIS_NONLINEAR)),
        ("thermal", rx!(ANALYSIS_THERMAL)),
        ("static", rx!(ANALYSIS_STATIC)),
    ];
    named
        .into_iter()
        .find(|(_, rx)| rx.found(&folded))
        .map_or("", |(key, _)| key)
}

/// Port of `analysis_of`: the FEA analysis type the words name, or "".
pub fn analysis_of(text: String) -> Result<String, String> {
    Ok(analysis(&text).to_owned())
}

// ------------------------------------------------------------------------------------------------
// shell or solid

/// `solid_is_kept` of folded words: every solid word sits in a clause that keeps part of the model solid.
fn keeps_solid(folded: &str) -> bool {
    let (mut clauses, mut from) = (Vec::new(), 0);
    for (start, end) in rx!(CLAUSES).spans(folded) {
        clauses.push(&folded[from..start]);
        from = end;
    }
    clauses.push(&folded[from..]);
    let solid = |c: &&str| rx!(SOLID_WORDS).found(c);
    let shell = |c: &&str| rx!(SHELL_WORDS).found(c);
    let kept = |c: &&str| rx!(KEEP_SOLID).found(c) || (rx!(BODY_NOUNS).found(c) && !shell(c));
    clauses.iter().any(solid)
        && clauses.iter().filter(|c| solid(c)).all(kept)
        && clauses.iter().any(|c| shell(c) && !solid(c))
}

/// Port of `solid_is_kept`: whether the words ask for a shell with some of the part kept solid.
pub fn solid_is_kept(text: String) -> Result<bool, String> {
    Ok(keeps_solid(&Said::new(&text).folded))
}

/// `mesh_as_of`: ("shell", "solid" or "", why, whether the table could not read the words alone).
fn mesh_as(text: &str) -> (&'static str, String, bool) {
    let said = Said::new(text);
    if said.text.is_empty() {
        return ("", String::new(), false);
    }
    let (shell, solid) = (said.hits(rx!(SHELL_WORDS)), said.hits(rx!(SOLID_WORDS)));
    let mut rest = said.folded.clone();
    for (start, end) in rx!(CANNOT_BE_SHELL).spans(&said.folded).into_iter().rev() {
        rest.replace_range(start..end, " ");
    }
    if rx!(NEGATED).found(&rest) {
        return (
            "",
            format!("taken back: {}", said.hits(rx!(NEGATED)).join(", ")),
            true,
        );
    }
    let both = [shell.clone(), solid.clone()].concat().join(", ");
    match (shell.is_empty(), solid.is_empty()) {
        (false, true) => ("shell", format!("shell words: {both}"), false),
        (true, false) => ("solid", format!("solid words: {both}"), false),
        (false, false) if keeps_solid(&said.folded) => (
            "shell",
            format!("a shell, with some kept solid: {both}"),
            false,
        ),
        (false, false) => ("", format!("both: {both}"), true),
        (true, true) => ("", "no mesh-as words".to_owned(), false),
    }
}

/// Port of `mesh_as_of_data`: what the words say about meshing the part as a shell or a solid.
pub fn mesh_as_of_data(text: String) -> Result<Value, String> {
    let (value, why, unsure) = mesh_as(&text);
    let by = if value.is_empty() { "" } else { "table" };
    Ok(json!({ "value": value, "by": by, "why": why, "unsure": unsure }))
}

/// Port of `mesh_as_answer`: a model's or a form's answer, "shell", "solid" or "".
pub fn mesh_as_answer(value: Value) -> Result<String, String> {
    let v = lower(str_or_empty(&value)?.trim_matches(space));
    let v = v.trim_matches(['.', '"', '\'', ' ']);
    Ok(if v == "shell" || v == "solid" { v } else { "" }.to_owned())
}

// ------------------------------------------------------------------------------------------------
// the purpose

/// `PurposeReading`: what the words say the job is.
#[derive(Default)]
struct Reading {
    route: &'static str,
    ask: &'static str,
    heat_in_solid: bool,
    topology: String,
    analysis: &'static str,
    why: String,
}

impl Reading {
    fn settled(&self) -> bool {
        !self.route.is_empty()
    }

    fn data(self) -> Value {
        json!({
            "route": self.route, "ask": self.ask, "heat_in_solid": self.heat_in_solid, "topology": self.topology,
            "analysis": self.analysis, "why": self.why,
        })
    }
}

fn asking(ask: &'static str, why: String) -> Reading {
    Reading {
        ask,
        why,
        ..Reading::default()
    }
}

fn fea(said: &Said, why: String) -> Reading {
    Reading {
        route: FEA_ROUTE,
        analysis: analysis(&said.text),
        why,
        ..Reading::default()
    }
}

fn flow(said: &Said, why: String) -> Result<Reading, String> {
    let topology = topology_of_words(said.text.clone())?;
    Ok(Reading {
        route: FLOW_ROUTE,
        topology,
        why,
        ..Reading::default()
    })
}

/// `", ".join(a + b + ...)`.
fn list(parts: &[&[String]]) -> String {
    parts.concat().join(", ")
}

/// `read_purpose`: where these words send the job.
fn purpose(text: &str) -> Result<Reading, String> {
    let said = Said::new(text);
    let (mut mechanics, fluid) = (said.hits(rx!(FEA)), said.hits(rx!(FLOW)));
    if said.has(rx!(COUPLED)) {
        return Ok(asking(
            ASK_DOMAIN,
            format!("coupled: {}", list(&[&said.hits(rx!(COUPLED))])),
        ));
    }
    let fea_q = said.question_words(rx!(FEA), rx!(PART_WORDS_FEA));
    let flow_q = said.question_words(rx!(FLOW), rx!(PART_WORDS_FLOW));
    if said.has(rx!(HEAT)) {
        let (cooling, solid) = (said.hits(rx!(COOLING)), said.hits(rx!(SOLID_HEAT)));
        if !cooling.is_empty() || !fluid.is_empty() {
            mechanics = fea_q;
        }
        return match (cooling.is_empty(), solid.is_empty()) {
            (false, true) if !mechanics.is_empty() => Ok(asking(
                ASK_DOMAIN,
                format!("cooling and mechanics: {}", list(&[&cooling, &mechanics])),
            )),
            (false, true) => Ok(Reading {
                route: ELECTRONICS_ROUTE,
                why: format!("cooling: {}", list(&[&cooling])),
                ..Reading::default()
            }),
            (true, false) => Ok(Reading {
                route: FEA_ROUTE,
                heat_in_solid: true,
                analysis: "thermal",
                why: format!("heat in a solid: {}", list(&[&solid])),
                ..Reading::default()
            }),
            (true, true) if !fluid.is_empty() && mechanics.is_empty() => {
                flow(&said, format!("heat in a flow: {}", list(&[&fluid])))
            }
            _ => {
                let all = list(&[&said.hits(rx!(HEAT)), &cooling, &solid, &mechanics]);
                Ok(asking(ASK_THERMAL, format!("heat, unclear: {all}")))
            }
        };
    }
    if !mechanics.is_empty() && !fluid.is_empty() {
        if said.has(rx!(FLOW_AS_LOAD)) {
            if said.has(rx!(NAMES_CFD)) {
                let all = list(&[&said.hits(rx!(NAMES_CFD)), &mechanics]);
                return Ok(asking(
                    ASK_DOMAIN,
                    format!("CFD named beside a fluid as the load: {all}"),
                ));
            }
            let mut read = fea(
                &said,
                format!("a fluid as the load: {}", list(&[&mechanics])),
            );
            if read.analysis.is_empty() {
                read.analysis = "static";
            }
            return Ok(read);
        }
        return match (fea_q.is_empty(), flow_q.is_empty()) {
            (false, true) => {
                let why = format!(
                    "mechanics: {} (part words: {})",
                    list(&[&fea_q]),
                    list(&[&fluid])
                );
                Ok(fea(&said, why))
            }
            (true, false) => {
                let why = format!(
                    "flow: {} (part words: {})",
                    list(&[&flow_q]),
                    list(&[&mechanics])
                );
                flow(&said, why)
            }
            _ => Ok(asking(
                ASK_DOMAIN,
                format!("both: {}", list(&[&mechanics, &fluid])),
            )),
        };
    }
    if !mechanics.is_empty() {
        return Ok(fea(&said, format!("mechanics: {}", list(&[&mechanics]))));
    }
    if !fluid.is_empty() {
        return flow(&said, format!("flow: {}", list(&[&fluid])));
    }
    let (shell, solid) = (said.hits(rx!(SHELL_WORDS)), said.hits(rx!(SOLID_WORDS)));
    let model = [shell, solid, said.hits(rx!(MODEL_WORDS))].concat();
    if !model.is_empty() {
        return Ok(fea(&said, format!("{MAKE_UP}: {}", list(&[&model]))));
    }
    Ok(asking(ASK_DOMAIN, "no cue".to_owned()))
}

const MAKE_UP: &str = "the model's make-up";

/// Port of `read_purpose_data`.
pub fn read_purpose_data(text: String) -> Result<Value, String> {
    purpose(&text).map(Reading::data)
}

/// `named_analysis`: the analysis the words name outright.
fn named(text: &str) -> Result<Reading, String> {
    let said = Said::new(text);
    let (names_fea, names_flow) = (said.hits(rx!(NAMES_FEA)), said.hits(rx!(NAMES_FLOW)));
    let unsettled = |why: &str| {
        Ok(Reading {
            why: why.to_owned(),
            ..Reading::default()
        })
    };
    if !names_fea.is_empty() && names_flow.is_empty() {
        return Ok(fea(&said, format!("names: {}", list(&[&names_fea]))));
    }
    if !names_flow.is_empty() {
        if !said
            .question_words(rx!(FEA), rx!(PART_WORDS_FEA))
            .is_empty()
            || said.has(rx!(FLOW_AS_LOAD))
        {
            return unsettled("a flow beside the part's mechanics");
        }
        if names_fea.is_empty() {
            return flow(&said, format!("names: {}", list(&[&names_flow])));
        }
    }
    unsettled(if names_fea.is_empty() {
        "names none"
    } else {
        "names both"
    })
}

/// Port of `named_analysis_data`.
pub fn named_analysis_data(text: String) -> Result<Value, String> {
    named(&text).map(Reading::data)
}

// ------------------------------------------------------------------------------------------------
// the conversation

/// The messages that are dicts, each with whose it is and its words.
fn said_by(messages: &Value) -> Result<Vec<(Value, String, String)>, String> {
    let mut out = Vec::new();
    for m in if truthy(messages) {
        iterate(messages)?
    } else {
        Vec::new()
    } {
        if let Some(role) = get(&m, "role") {
            let role = role.and_then(Value::as_str).unwrap_or_default().to_owned();
            let content = get(&m, "content").flatten().unwrap_or(&Value::Null);
            // only the user's and the assistant's words are read
            let content = if role == "user" || role == "assistant" {
                str_or_empty(content)?
            } else {
                String::new()
            };
            out.push((m, role, content.trim_matches(space).to_owned()));
        }
    }
    Ok(out)
}

/// Whether a text is a question of ours, alone or closing a longer one.
fn closes_with(content: &str, question: &str) -> bool {
    content
        .strip_suffix(question)
        .is_some_and(|before| before.is_empty() || before.ends_with("\n\n"))
}

fn question(kind: &str) -> &'static str {
    QUESTIONS
        .iter()
        .find(|(k, _)| *k == kind)
        .map_or("", |(_, q)| q)
}

fn asked(messages: &[(Value, String, String)]) -> &'static str {
    let ours = messages.iter().filter(|(_, role, _)| role == "assistant");
    ours.flat_map(|(_, _, content)| QUESTIONS.iter().find(|(_, q)| closes_with(content, q)))
        .map(|(kind, _)| *kind)
        .next()
        .unwrap_or("")
}

/// Port of `question_asked`: which purpose question the application already asked, "" when none.
pub fn question_asked(messages: Value) -> Result<String, String> {
    Ok(asked(&said_by(&messages)?).to_owned())
}

/// Port of `general_question`: a question about meshing in general, whose element words settle no route.
pub fn general_question(text: String) -> Result<bool, String> {
    Ok(rx!(ASKS).found(&fold(&text)) && purpose(&text)?.why.starts_with(MAKE_UP))
}

/// Port of `with_analysis`: the conversation with an analysis kept on the user's latest message.
pub fn with_analysis(messages: Value, analysis: String) -> Result<Vec<Value>, String> {
    let mut out = if truthy(&messages) {
        iterate(&messages)?
    } else {
        Vec::new()
    };
    if !SET_ANALYSES.iter().any(|(key, ..)| *key == analysis) {
        return Ok(out);
    }
    let users = |m: &Value| get(m, "role").flatten().and_then(Value::as_str) == Some("user");
    if let Some(at) = out.iter().rposition(users) {
        let mut message = dict(&out[at])
            .cloned()
            .ok_or("NotImplementedError: a message with keys other than str")?;
        message.insert(ANALYSIS_SET.to_owned(), json!(analysis));
        out[at] = Value::Object(message);
    }
    Ok(out)
}

/// `_set_reading`: the route Opus kept on a user's message, with its plain line.
fn set_reading(message: &Value, text: &str) -> Result<Option<(Reading, &'static str)>, String> {
    let kept = str_or_empty(get(message, ANALYSIS_SET).flatten().unwrap_or(&Value::Null))?;
    let found = SET_ANALYSES.into_iter().find(|(key, ..)| *key == kept);
    Ok(found.map(|(_, route, topology, line)| {
        let read = Reading {
            route,
            topology: topology.to_owned(),
            analysis: if route == FEA_ROUTE {
                analysis(text)
            } else {
                ""
            },
            why: "Opus read it in the user's words".to_owned(),
            ..Reading::default()
        };
        (read, line)
    }))
}

/// `_latest_word`: the latest message that settles the analysis by itself, with the plain line of one kept on it.
fn latest_word(
    messages: &[(Value, String, String)],
) -> Result<Option<(Reading, &'static str)>, String> {
    let users = messages
        .iter()
        .filter(|(_, role, text)| role == "user" && !text.is_empty());
    let users: Vec<_> = users.collect();
    for (i, (message, _, text)) in users.iter().enumerate().rev() {
        if let Some(kept) = set_reading(message, text)? {
            return Ok(Some(kept));
        }
        if i == 0 {
            break;
        }
        let named = named(text)?;
        if named.settled() {
            let full = purpose(text)?;
            return Ok(Some((
                if full.route == named.route {
                    full
                } else {
                    named
                },
                "",
            )));
        }
    }
    Ok(None)
}

/// Port of `set_analysis_line`: the plain line of a kept analysis while it is the latest word on it; on Opus's part
/// (`opus`) the route Opus set last, whatever a later message names.
pub fn set_analysis_line(messages: Value, opus: bool) -> Result<String, String> {
    if opus {
        let kept = opus_set(&messages)?.map(|(message, _)| set_reading(&message, ""));
        let line = kept.transpose()?.flatten();
        return Ok(line.map_or("", |(_, line)| line).to_owned());
    }
    let latest = latest_word(&said_by(&messages)?)?;
    Ok(latest.map_or("", |(_, line)| line).to_owned())
}

/// Port of `reading_for_data`: the conversation's purpose, as the application routes it.
pub fn reading_for_data(messages: Value) -> Result<Value, String> {
    let messages = said_by(&messages)?;
    if let Some((latest, _)) = latest_word(&messages)? {
        return Ok(latest.data());
    }
    let kind = asked(&messages);
    if !kind.is_empty() {
        // the user's first reply after the question
        let ours = |(_, role, text): &(Value, String, String)| {
            role == "assistant" && closes_with(text, question(kind))
        };
        let after = messages.iter().skip_while(|m| !ours(m)).skip(1);
        let mut replies = after.filter(|(_, role, text)| role == "user" && !text.is_empty());
        if let Some((_, _, said)) = replies.next() {
            let answer = if kind == ASK_THERMAL {
                purpose(&format!("heat: {said}"))?
            } else {
                purpose(said)?
            };
            if answer.settled() {
                return Ok(answer.data());
            }
        }
    }
    let mut texts = Vec::new();
    for (_, _, text) in messages
        .iter()
        .filter(|(_, role, text)| role == "user" && !text.is_empty())
    {
        if !general_question(text.clone())? {
            texts.push(text.as_str());
        }
    }
    let read = purpose(&texts.join("\n"))?;
    if read.settled() || kind.is_empty() {
        return Ok(read.data());
    }
    let why = format!("still unclear after the {kind} question: the generic path");
    Ok(Reading {
        route: FLOW_ROUTE,
        why,
        ..Reading::default()
    }
    .data())
}

// ------------------------------------------------------------------------------------------------
// Opus's route, before the plan step

/// Port of `with_route_set`: the conversation with Opus's route kept on the user's latest message, and whether the part
/// is its to mesh.
pub fn with_route_set(
    messages: Value,
    analysis: String,
    opus: bool,
    dimensionality: String,
) -> Result<Vec<Value>, String> {
    let known = SET_ANALYSES.iter().any(|(key, ..)| *key == analysis);
    let mut out = with_analysis(messages, analysis)?;
    let users = |m: &Value| get(m, "role").flatten().and_then(Value::as_str) == Some("user");
    let at = out.iter().rposition(users).filter(|_| known);
    let two_d = dimensionality
        .trim_matches(space)
        .eq_ignore_ascii_case(TWO_D);
    if let Some(Value::Object(row)) = at.map(|at| &mut out[at]) {
        row.shift_remove(OPUS_OFF);
        row.shift_remove(DIMENSIONALITY_SET);
        if two_d {
            row.insert(DIMENSIONALITY_SET.to_owned(), json!(TWO_D));
        }
        if two_d || !opus {
            row.insert(OPUS_OFF.to_owned(), json!(true));
        }
    }
    Ok(out)
}

/// `bool(message.get(key))`.
fn holds(message: &Value, key: &str) -> bool {
    get(message, key).flatten().is_some_and(truthy)
}

/// `_opus_set`: the user message carrying the route Opus set last, unless a later one asks for what Opus meshes.
fn opus_set(messages: &Value) -> Result<Option<(Value, Reading)>, String> {
    let mut users = said_by(messages)?;
    users.retain(|(_, role, text)| role == "user" && !text.is_empty());
    for (i, (message, _, text)) in users.iter().enumerate().rev() {
        let Some((reading, _)) = set_reading(message, text)? else {
            continue;
        };
        for (_, _, later) in users[i + 1..].iter().filter(|_| holds(message, OPUS_OFF)) {
            // `_route_back_to_opus`: a flow named outright, or a solid mesh
            if named(later)?.route == FLOW_ROUTE || mesh_as(later).0 == "solid" {
                return Ok(None);
            }
        }
        return Ok(Some((message.clone(), reading)));
    }
    Ok(None)
}

/// Port of `two_d_set`: whether the route Opus set last is a 2D case it handed to the kept 2D route.
pub fn two_d_set(messages: Value) -> Result<bool, String> {
    let kept = opus_set(&messages)?;
    Ok(kept.is_some_and(|(message, _)| {
        holds(&message, OPUS_OFF)
            && get(&message, DIMENSIONALITY_SET)
                .flatten()
                .is_some_and(|d| d == TWO_D)
    }))
}

/// Port of `opus_route_data`: which of Opus's routes the conversation is on, with the reading Opus kept.
pub fn opus_route_data(messages: Value) -> Result<Value, String> {
    let Some((message, reading)) = opus_set(&messages)? else {
        let unsaid = Reading {
            why: "nothing set by Opus yet".to_owned(),
            ..Reading::default()
        };
        return Ok(json!({ "$tuple": ["unsaid", unsaid.data()] }));
    };
    let route = if holds(&message, OPUS_OFF) {
        "off"
    } else if reading.route == FEA_ROUTE {
        "fea"
    } else if reading.route == FLOW_ROUTE && !reading.topology.is_empty() {
        "cfd"
    } else {
        "unsaid"
    };
    Ok(json!({ "$tuple": [route, reading.data()] }))
}

// ------------------------------------------------------------------------------------------------
// what is said

/// `PurposeReading(**reading)`: its fields, each its default when not given; Python's errors for any other.
fn fields_of(reading: &Value) -> Result<Map<String, Value>, String> {
    let given = dict(reading).ok_or_else(|| match get(reading, "") {
        Some(_) => "TypeError: keywords must be strings".to_owned(),
        None => format!(
            "TypeError: meshpipeline.application.purpose_map.PurposeReading() argument after ** must be a mapping, not {}",
            type_name(reading)
        ),
    })?;
    let mut fields = Reading::default().data();
    for (k, v) in given {
        let field = fields.get_mut(k).ok_or_else(|| {
            format!("TypeError: PurposeReading.__init__() got an unexpected keyword argument '{k}'")
        })?;
        *field = v.clone();
    }
    Ok(fields.as_object().cloned().unwrap_or_default())
}

/// A field looked up in a table by its value: only a str is a key of one, and a list or dict is Python's TypeError.
fn key(v: &Value) -> Result<&str, String> {
    match type_name(v) {
        kind @ ("list" | "dict" | "set") => Err(format!("TypeError: unhashable type: '{kind}'")),
        _ => Ok(v.as_str().unwrap_or_default()),
    }
}

/// Port of `own_choices`: the buttons under this module's own questions, None for any other reply.
pub fn own_choices(reply: String) -> Result<Option<Vec<Value>>, String> {
    let text = reply.trim_matches(space);
    if QUESTIONS.iter().any(|(_, q)| closes_with(text, q)) {
        return Ok(Some(Vec::new()));
    }
    let button = |(_, label, v1): &(&str, &str, bool)| {
        let said = if *v1 {
            (*label).to_owned()
        } else {
            format!("{label} (coming soon)")
        };
        json!({ "label": said, "send": said, "soon": !v1 })
    };
    Ok(closes_with(text, ANALYSIS_QUESTION).then(|| ANALYSES.iter().map(button).collect()))
}

/// `coming_soon_note` of an analysis as given.
fn soon_note(analysis: &Value) -> Result<String, String> {
    let known = ANALYSES.iter().find(|(k, ..)| analysis == k);
    if !truthy(analysis) || known.is_some_and(|(_, _, v1)| *v1) {
        return Ok(String::new());
    }
    key(analysis)?;
    let label = known.map_or_else(
        || str_or_empty(analysis),
        |(_, label, _)| Ok((*label).to_owned()),
    )?;
    let first = format!(
        "{label} is coming soon. For now the part is meshed as for static stress: the same "
    );
    Ok(first + "solid mesh, with every face named, so you can set up the rest in your solver.")
}

/// Port of `coming_soon_note`: the plain note for an analysis type not meshed as itself yet, "" otherwise.
pub fn coming_soon_note(analysis: String) -> Result<String, String> {
    soon_note(&json!(analysis))
}

/// Port of `fea_hold_text_data`: what the chat says while an FEA part is checked.
pub fn fea_hold_text_data(reading: Value, solid: bool) -> Result<String, String> {
    let fields = fields_of(&reading)?;
    let note = if truthy(&fields["heat_in_solid"]) {
        HEAT_IN_SOLID_NOTE.to_owned()
    } else {
        soon_note(&fields["analysis"])?
    };
    let hold = if solid { FEA_SOLID_HOLD } else { FEA_HOLD };
    Ok(if note.is_empty() {
        hold.to_owned()
    } else {
        format!("{hold} {note}")
    })
}

/// Port of `solid_fea_data`: whether the words make this the engineer's FEA solid - the FEA route, no shell asked for.
pub fn solid_fea_data(reading: Option<Value>, messages: Value) -> Result<bool, String> {
    let Some(reading) = reading.filter(|r| !r.is_null()) else {
        return Ok(false);
    };
    if fields_of(&reading)?["route"] != FEA_ROUTE {
        return Ok(false);
    }
    let mut words = Vec::new();
    for m in if truthy(&messages) {
        iterate(&messages)?
    } else {
        Vec::new()
    } {
        if get(&m, "role").flatten().and_then(Value::as_str) == Some("user") {
            words.push(str_or_empty(
                get(&m, "content").flatten().unwrap_or(&Value::Null),
            )?);
        }
    }
    Ok(mesh_as(&words.join(" ")).0 != "shell")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_words_choose_the_way() {
        let route = |t: &str| purpose(t).unwrap().route;
        assert_eq!(
            route("CFD mesh for water flowing through this pipe bend"),
            FLOW_ROUTE
        );
        assert_eq!(route("stress analysis of the inlet manifold"), FEA_ROUTE);
        assert_eq!(route("keep the chips cool"), ELECTRONICS_ROUTE);
        assert_eq!(purpose("mesh this").unwrap().ask, ASK_DOMAIN);
    }

    #[test]
    fn a_shell_with_some_kept_solid_is_a_shell() {
        assert_eq!(
            mesh_as("Shell every panel, keep thick regions solid").0,
            "shell"
        );
        assert!(mesh_as("no tets please").2);
        let said = json!([{"role": "user", "content": "mesh it"}, {"role": "assistant", "content": QUESTIONS[1].1}]);
        assert_eq!(question_asked(said).unwrap(), ASK_DOMAIN);
    }

    #[test]
    fn opus_hands_a_2d_case_over_until_a_later_message_asks_for_what_it_meshes() {
        let said = json!([{"role": "user", "content": "a 2D airfoil"}]);
        let kept = with_route_set(said, "cfd".into(), true, "2D".into()).unwrap();
        assert!(two_d_set(json!(kept)).unwrap());
        let later = [
            kept,
            vec![json!({"role": "user", "content": "make it a solid instead"})],
        ]
        .concat();
        assert!(!two_d_set(json!(later)).unwrap());
    }
}
