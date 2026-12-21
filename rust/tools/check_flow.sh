#!/usr/bin/env bash
# rust/flow-rs reads a conversation back as the questionnaire's steps, and rust/plan-submission-rs writes the plan from it.
# Every code point c is put inside and beside the words that give a condition or an answer, and random conversations - real
# declarations, the application's own lines, buttons and typed answers - are read whole by every function of both. The
# originals and the built ports must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/flow-rs/python", "rust/plan-submission-rs/python"]
from meshpipeline.agents.intake import flow as P
from meshpipeline.agents.intake import plan_submission as PP
import flow_rs as R
import plan_submission_rs as RP


def talk(seed):
    """Random conversations over every function of both modules."""
    import random
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.agents.intake.approval import PROCEED_ASK, REPAIR_PROCEED_ASK
    from meshpipeline.application import geometry_confirmation as GC
    from meshpipeline.application import purpose_map as pm
    rng = random.Random(seed)
    c = lambda *a: rng.choice(a)
    n, bad = 0, []

    def decl():
        k=c("fea","cfd","cfd","cfd","thermal")
        r={"input_kind":c("body-surface","fluid-domain","solid-body","solid-assembly"),"flow":c("internal","external"),"part":c("","a tube","bracket"),"unit":c("mm","m",None),"size_mm":c([10,20,30],None),"flow_axis":c("+x","-y",None),"reference_length_mm":c(100,None),"grounded":c(True,False),
           "openings":[{"id":i,"name":c("inlet","outlet","b_2"),"role":c("inlet","outlet","not_an_opening"),**c({"diameter_mm":c(10,40)},{"width_mm":4,"height_mm":5}),"centroid_mm":c([1,2,3],None)} for i in range(rng.randint(0,3))],"check_mode":{"fea":"fea","thermal":"thermal"}.get(k,"")}
        b=GC.body_of(r)
        for n,v in {"extents":c(None,{"upstream":5,"downstream":15,"lateral":5,"vertical":5}),"bodies":c(1,3,None)}.items(): setattr(b,n,v)
        try: t=GC.confirmation_message(b)
        except Exception: t=P.latest_declaration([]) or GC.CONFIRMED_MARK+" x, input_kind solid-body; the fluid flows around it. The fluid travels along +x."
        return t+c(""," Repair: x (repair_goal standalone).","","")
    U=["FEA, static stress","CFD please, air flows around it","mesh it","modal","Buckling","what is modal?","OK","ok","go ahead","Proceed","water at 3 m/s","make it 50 m/s","air, 40, wall functions","Resolve the wall (y⁺ ≈ 1)","finer around the air intake","2 mm on the holes","The flow goes through the inside","around","inside it","is it ok?","I confirmed the geometry check. Go on.","oil at 60 °C and 2 l/min","keep those","",None,"thanks","make it a modal analysis","The part's strength, stress or vibration (FEA)","y+ 30","use the default"]
    def convo():
        out=[]
        if rng.random()<.6: out.append({"role":"assistant","content":pm.UPLOAD_ACKNOWLEDGEMENT})
        for _ in range(rng.randint(0,7)):
            if rng.random()<.5: out.append({"role":"user","content":c(*U)})
            else: out.append({"role":"assistant","content":c(decl(),decl(),PROCEED_ASK,REPAIR_PROCEED_ASK,"Sure.\n\n"+PROCEED_ASK,"Changed from the last summary: x.\n\n"+PROCEED_ASK,pm.ANALYSIS_QUESTION,"Hm.\n\n"+pm.ANALYSIS_QUESTION,P.FLOW_KIND_QUESTION,"x\n\n"+P.FLOW_KIND_QUESTION,P.EXTERNAL_LEAD+" air at 20 °C at 10 m/s, with x","Yes.\n\n"+P.INTERNAL_TAKEN+" water",PT.ASK_LINE,PT.HOLD_LINE,pm.DOMAIN_QUESTION,"hello",None,"GEOMETRY CHECK (drawing your part): x")})
            if rng.random()<.03: out.append(c(None,5,"x",{"role":"tool","content":"t"},{}))
        return out

    ports = [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet", "diameter_mm": 4}, {"name": "wall", "type": "wall"}]
    one = """conditions_question latest_declaration route_of read_messages steps user_texts latest_user analysis_said analysis_defaulted flow_kind_of flow_conditions
        conditions_asked conditions_open conditions_ask_after_plan conditions_answered conditions_due cfd_declared repair_only owned plan_line""".split()

    def same(old, new, fn, *a, **k):
        nonlocal n
        n += 1
        got = []
        for m in (old, new):
            try:
                got.append(repr(getattr(m, fn)(*a, **k)))
            except Exception as e:  # noqa: BLE001 - the error is the answer
                got.append((type(e).__name__, str(e)))
        if got[0] != got[1]:
            bad.append((fn, str(a)[:300], str(k), *map(str, got)))

    for _ in range(700):
        m, live = convo(), c(True, False)
        for fn in one:
            same(P, R, fn, m)
        for fn in ("fea_plan_due", "cfd_plan_due", "repair_plan_due", "plan_due", "return_line"):
            same(P, R, fn, m, approval_live=live)
        same(P, R, "turn_mode", m, approval_live=live, plan_was_shown=c(True, False))
        same(P, R, "conditions_changed_at_plan", c(*U), m)
        same(P, R, "conditions_kept_at_plan", c(*U), m)
        same(P, R, "geometry_flow_kind", {"flow_kind": {"kind": "undecided", "flow": "internal"}, "openings": []}, m)
        same(PP, RP, "cfd_case", m, ports)
        try:
            case = PP.cfd_case(m, ports)
        except Exception:  # noqa: BLE001
            case = None
        if case:
            same(PP, RP, "cfd_submission", m, case, engine="cfMesh", engine_params={"a": 1})
        same(PP, RP, "fea_submission", m, engine="Gmsh", engine_params={})
        same(PP, RP, "repair_submission", m, engine="Gmsh", engine_params={})
        same(PP, RP, "with_conditions_sentence", m, {"request_txt": "Mesh it.", "patches": ports})
    return n, bad


def run(part):
    if isinstance(part, str):
        return talk(part)
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        said = [{"role": "user", "content": f"a{c}r at 5{c}m/s{c}, y{c}+ {c}1"}]
        for fn, *arg in (("flow_conditions", said), ("conditions_only", f"wall{c}functions{c}, 5 °{c}C oil {c}"), ("asks_something", f"{c}wh{c}t{c}is"),
                         ("plain_step_answer", f"moda{c}{c}x{c}y"), ("step_of", f"Hm.{c}\n\nWhat will you analyze?{c}"), ("conditions_given", f"{c}k{c}ω low{c}re{c}")):
            n += 1
            a, b = getattr(P, fn)(*arg), getattr(R, fn)(*arg)
            if a != b:
                bad.append((hex(cp), fn, arg, a, b))
    return n, bad


if __name__ == "__main__":
    # every code point, but every 16th past the last assigned letters (one rule for all of them)
    cps = [c for c in range(0x110000) if c < 0x32400 or c % 16 == 0]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [cps[i:i + 2000] for i in range(0, len(cps), 2000)] + [f"seed {i}" for i in range(10)]):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
