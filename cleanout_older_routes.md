# Older routes still live next to Opus (inventory, 19 Dec, main 00d81f5e9)

Opus owns a part (engineer_chat.owns) from the upload on for: an FEA solid, and CFD round or through a part, from CAD
or a triangle file. No setting or env var switches Opus off: the choice is made in code, per kind.

Routes with no Opus path (they keep their own code): FEA shell and shell + solid (mixed), 2D plane stress, FEA analysis
decks with bolts / supports / loads (engines/model_route), ECXML thermal, drawings, electronics cooling, and a CFD
engine the user named himself.

Legend: **delete** = Opus covers every route that reaches it; **guard** = shared with a kept route, so it stops for Opus's
parts only; **keep** = a kept route needs it, or it is a rail.

## 1. Which check decides (batch 1, done: c46859c348)

| Path | Reached by | Opus covers? | Action |
|---|---|---|---|
| Two checks, `applies` (plan step on) and `early_route` (before it), each call site reading one | every Opus part | yes | **one check `owns`**; `applies` stays only where the step matters (who answers a turn) |
| `card_press._opus_keeps_card` (#623), `card_press._engineer` | card reads, Proceed | yes | folded into `owns` |

## 2. Chat and card (api/v1/chat.py, application/card_press.py)

| Path | Reached by | Opus covers? | Action |
|---|---|---|---|
| `_early_reply` gives up when the authority restages (`_settle_route_change`, `_settle_remark`) or sets the stage's flow (`_settle_stated_flow`): the older stage line shows and Opus is never asked | Opus parts before the plan step | yes | **guard**: keep the bookkeeping, take the line back, ask Opus |
| node_intake's plan reply stays when Opus already spoke (`_engineer_reply(first=True)` returns None) | Opus parts at the plan step | yes | **guard** |
| `brief["proceed_ask"] = ap.PROCEED_ASK` on Opus's brief | every Opus card | yes | **delete** for Opus |
| `_send_waiting` asks Opus without marking the early route (the "purpose not said" line can be stale) | Opus parts before the plan step | yes | **fix** |
| `_requirement_reply`, `_question_reply`, `_while_running_reply`, `_while_checking_reply`, `_after_the_check`, `_before_route_reply`, `_send_back`, `_read_kept_notes`, node_intake turn | kept routes; Opus parts only while Opus is unreachable | kept routes need them | **keep** (rule 2: the fallback while Opus is down) |
| `card_press._plan_rows`, `sync_plan`, `_read_notes_first` | kept routes | n/a | **keep** |

## 3. Intake (agents/intake/)

| Path | Reached by | Opus covers? | Action |
|---|---|---|---|
| `message.ask_flow_kind` (GET check): the fixed "through or around?" question | Opus flow parts with the kind unsaid; Opus asks it too, so it is asked twice | yes | **guard** |
| `message.ask_unit_that_holds` on a refused confirm | Opus parts before the plan step | yes (`set_unit`) | **guard** |
| `message.yes_with_nothing_pending` | Opus before the plan step (reply stored then taken back) | yes | **guard** |
| `_settle_cfd_conditions`, `_settle_geometry_hold` purpose line (model call, then taken back) | Opus before the plan step | yes | **guard** the wasted writing; keep the naming queue |
| `agent._engineer_cfd` guards `then_ask` only; `conditions_reply.said_back`, `step_ack`, `plan_lead` run on Opus parts | Opus parts | yes | **guard** |
| `_settle_fea_analysis`, `analysis_question_due` past the `fea_declared` check, `flow.return_line` ANALYSIS branch, `flow.turn_mode` MODE_ANSWER branch | nobody (provably unreachable) | n/a | **delete** |
| `approval.confirm_pending_approval` job_id fast path | nobody (`arm_for_press` handles it first) | n/a | **delete** |
| `plan_reply.answer_owed` `write_fn`, `answer_question` `ask_fn` | tests only | n/a | **delete** |
| plan-step word rules (`plan_talk`, consent, hedge, `PRESS_PROCEED`, `KEPT_LINE`) | kept routes; Opus while unreachable | kept routes need them | **keep** |
| `change_reply.written` (Changes box) | every kind | partly | **keep** (listed for a later round) |

## 4. Engines and pipeline

| Path | Reached by | Opus covers? | Action |
|---|---|---|---|
| `pipeline/engine_select.engine_first_pick` + `decision_record.first_pick` | every CFD run, now a no-op (bodyfit is pinned at start) | yes | **delete** (keep the FIRST_PICK tables the intake ranking reads) |
| `application/pipeline_run._engine_for_asks` | every CFD run, overwritten by `cfd_engineer.start_engine` | yes | **delete** |
| `engine_select.engine_for_asks` (ENG-10): notes move an Opus CFD run to snappy / cfMesh | Opus CFD runs with layer, growth or placed-size notes | yes (Opus reads the words) | **guard** |
| Engine fallback ladder after an Opus stop that asked the user a question | Opus runs that stop to ask | yes | **fix**: a question stop is not an engine failure |
| Engine fallback ladder and CFD wrap rung after a real Opus failure | Opus runs that fail | no | **keep** (rule 1 rail: a valid mesh is always delivered) |
| `bodyfit/pack.py`, `bodyfit/builder_guidance.py`, `bodyfit/spec._prompt/_tools`, `"bodyfit"` in `engine_fallback.RULES_PLANNED` | nobody (bodyfit always gets Opus's driver) | yes | **delete** |
| FEA rule sizing at the stage (`geometry_check.size_fea_plan`, `fea_plan_options`, `big_sizing`), up to 30 min whose result is thrown away | every FEA upload, Opus solids included | yes for solids | **guard**: skip on Opus's solids |
| `fea_driver.drive` and its rule plan / ladder | shell, mixed, surface files, model_route, the Opus shell handoff | no | **keep** |
| `volume_ai_decide/find/pictures` | nobody (no importer) | n/a | **delete** |

## 5. Moving a kept route to Opus would need

- **FEA shell and mixed**: Opus tools for mid-surface extraction and shell sizing (the ANSA-way shell tools), a mixed delivery (shell + solid files with ties), and a review that scores shells (EVEN-1, STRUCT-A).
- **Analysis decks (bolts, supports, loads)**: a deck-writing tool for Opus (Abaqus / Nastran cards from model_route) and checks that every named load and support lands on a face.
- **2D plane stress**: a 2D route in the engineer (gmsh 2D tools, a 2D review).
- **ECXML thermal and electronics cooling**: Opus tools over snappy multi-region and snapgrid (regions per material, the ECXML reader), a conjugate-heat-transfer review, and the electronics chat words.
- **Drawings**: a drawing reader that hands Opus a solid; today it is its own pipeline.
- **A CFD engine the user named**: stays a typed override by design (engine policy: auto-choose, typed override only).
