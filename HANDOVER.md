# Older-routes clean-out: handover (19 Dec)

Branch `cleanout/older-routes`, off main `00d81f5e9`. Nothing pushed, nothing deployed. Integration merges.
Inventory: `cleanout_older_routes.md`. Brief: `hexera_briefs/CLEANOUT_no_dead_ends.md` (on Areen's laptop).
Done means:
1. A fresh re-audit finds nothing left to DELETE or ROUTE-TO-OPUS, except shell / 2D / thermal.
2. The full suite shows no new failures against main.
3. A live run on dev-areen passes for each route.

## Batches committed

| sha | what | tests |
|---|---|---|
| c46859c348 | One check `engineer_chat.owns`. Moved onto it: card_press._row / missing / _start_plan, chat._send_waiting / _no_card_yet / _brief / _history_brief, chat_attachments.run_takes_files. `applies` stays only where the step decides who answers. | 528 affected files: 0 new failures vs main. test_opus_owns 11/11. |
| 9ed651478e | Console: two branches only Opus's brief reached (`planRows` engineer rows, `replaced` state) deleted; `ui/` copy identical. | `node --check` only (no node_modules). |
| 427660b6c9 | `purpose_map.opus_route` / `with_route_set` + Opus tool `engineer/ws_tools/_route_set.py`. NOT LOADED (leading `_`). | 34/34 (local). |
| 080057c059 | WIP deadmods: deleted build_ledger_backfill, bodyfit/fill_watch, cfd_local_quality, model_run (+tests). | see combined run |
| 644fbd70a8 | WIP dead: volume_ai_* loop + prompts deleted; stale older-route tests on Opus kinds fixed. | see combined run |
| a5423f3db2 | WIP cfdpipe: engine_first_pick, decision_record.first_pick, _engine_for_asks, bodyfit builder leftovers deleted. ENG-10 guarded. Question stop is no engine failure. | see combined run |
| 5e4645b195 | WIP feasize: rule sizing skipped on Opus's parts; geometry.py reads owns. | see combined run |
| 39b864ced7 | WIP sendback: Opus parts' send-back / Changes box go to Opus. Regex and the fixed promise removed for Opus parts. | see combined run |
| c764b20e3a | WIP intake: stopped mid-edit (message, agent, flow, approval, plan_reply). | see combined run |
| 87e43d54ff | WIP chat: `_early_reply` → `_opus_turn`, no old-intake fallback on Opus parts. | see combined run |

**Combined run.** All WIP edits together, on hexsweep-3, before the WIP commits. 621 files: workspace, api, agents, engineer, application, pipeline, worker, plus the touched engines tests. 90 failures, **33 new vs main**:
- 14 in `tests/unit/agents/builder/` (cfdpipe; the deleted `bodyfit/pack.py` and builder prompt/tools are still pinned):
  - test_builder_prompt_authority
  - test_builder_tool_registry
  - test_builder_turn_contract
  - test_builder_review_repeat_stop
- 17 in intake / approval / plan-step tests (intake + chat, both mid-edit):
  - test_approval_transaction::test_a_session_already_linked_never_re_dispatches
  - api/test_consent_idempotency::test_an_approval_of_an_already_linked_session_answers_its_job_and_dispatches_nothing
    - These two pin the deleted `confirm_pending_approval` job_id fast path. Check that the proof holds, then update.
  - test_fea_intake (2) and test_render_first_intake (1): they pin the deleted analysis question
  - test_plan_click_answers, test_plan_questions, test_plan_reply: plan_reply's write_fn / ask_fn removed
  - test_standard_questionnaire (3)
  - engineer/test_engineer_cfd: imports the removed `agent._engineer_cfd`
  - engineer/test_engineer_reads_every_file::test_the_engineers_unit_change_is_made_by_the_intake_authority_under_the_lock
  - workspace/test_study_lead_before_build (2)
- 4 send-back tests (sendback or chat):
  - test_chat_send_back (2)
  - engineer/test_engineer_live_run_1 change-plan tests (2)

pypdf collection errors are the environment's, the same on main.

**Base for comparison.** main `824e01362` full suite on hexsweep-3, run in parallel (-P 28): 1,991 files, **367 failing ids**. List: `base_failures_main_824e01362.txt` (next to this file). `00d81f5e9` changes only `card_press.py` and `test_opus_from_upload.py` on top of it. Parallel runs flake (shared /tmp basetemp, timing): rerun a "new" failure alone before believing it.

## Agents stopped at cut-over (each committed as its WIP batch above)

- **cfdpipe.**
  - Update the 14 builder tests above.
  - Ladder / wrap rung hand-back: integration's condition is that a ladder or wrap mesh must get Opus's review-and-fix, and the user is told which mesher and why. Not built and not sized: find where `engine_fallback.node_engine_fallback` / `cfd_wrap.node_cfd_wrap` deliver, and route the result into cfd_engineer's review.
  - `_SWITCHABLE_SOURCES` (engine_select ~180) and engine_select ~289/293: confirm no silent move off bodyfit.
- **feasize.**
  - Time saved not measured. Time `size_fea_plan` on 2-3 real FEA solids, old vs guarded. Integration wants that number for Areen.
  - Its stage-card cleanup (stand / part_matches / next_run_offers on Opus parts) is unfinished.
- **intake.** Stopped while starting flow.py / approval.py / plan_reply.py / agent.py. Integration's scope for it:
  - (b) opus_reads covers `owns`, so `_settle`'s deciding word rules stop on Opus parts before the plan step; keep only the naming queue.
  - (g) remove the `_opus_reachable` 15-min old-intake fallback: retry Opus and tell the user plainly.
  - Guard `ask_flow_kind` / `ask_unit_that_holds` / `yes_with_nothing_pending` / `_settle_cfd_conditions` on owns.
  - Dead code (proofs in `cleanout_older_routes.md` §3).
  - Report any Opus tool that is missing (e.g. setting the stage's flow kind from the words).
- **chat.**
  - Make tests green.
  - `_go_on_by_itself` on owns (CFD too).
  - Trim Opus's brief to what the console reads: `Stage.brief` reads only `mesh_plan.engineer`; drop purpose / engine / input / checks / proceed_ask / state / plan.
  - The older reply functions must be unreachable on Opus parts; list which become dead.
  - `_opus_reachable` reads `CR.front`, which returns WITHDRAWN rows: check.
- **sendback.** Stopped while on change_request / change_reply / fea_local_rework.
  - Finish routing; the accept-mode second look must be Opus's review.
  - Fix the 4 tests above.
- **dead.** Docs pass not done: docs still calling internal / triangle CFD an older route. Flags were confirmed (inventory): none switches Opus vs older.
- **deadmods.** Import-graph reachability pass not finished. Redo from the entry points (API app, workers, CLI, deploy files).
- **feaeng** (fea_engineer `_safety_build` at 1/20 of the part size, `_fallback_end` code-written words): stopped before it wrote to the worktree, so **nothing committed**. Redo:
  - size derived from the part / Opus's own sizes;
  - words Opus's;
  - an unreviewed mesh never shown as reviewed;
  - prefer handing the safety mesh to Opus's review.

## Open wiring: route tool (427660b6c9)

Rename `engineer/ws_tools/_route_set.py` → `route_set.py` in the same commit as:
- **A.** `engineer_chat.early_route`: use `kind, reading = pm.opus_route(messages)`.
  - `OPUS_NOT` → None.
  - A purpose with no route read → `EARLY_CFD` if cfd_path, `EARLY_FEA` if solid_path, else None.
  - `OPUS_FEA` → `EARLY_FEA` if `_stage_says_solid`.
  - Flow on a non-engineer upload → None.
  - Otherwise `EARLY_CFD` if `OPUS_CFD`, else `EARLY_UNSAID`.
- **B.** `engineer_chat.early_through`: `_kind, reading = pm.opus_route(...)`.
- **C.** `chat._after_reply`: a `_route_set` step next to `_part_again`.
  - Read `RS.pending(sid, key)`.
  - Drop the request (`RS.settled(..., RS.FAILED)`) if `EC.owed(sid)["key"] != key` or `flow.latest_declaration(messages)`.
  - Else `repo.set_messages(db, sid, RS.applied(messages, row))` under `get_for_update`, and mark it `RS.DONE`.
  - If `RS.follow_text(row)` and `EC.owns(held)`, `EC.ask(held, kind=RS.FOLLOW_KIND, text=...)`.
  - Never raise.
  - Check whether the naming must be queued again (`gh.purpose_from`, as `_restage` does).
- **D.** Tests: test_opus_owns ~63-64 and test_opus_from_upload ~72. The cooling-word case becomes Opus's.

Also found: `card_rule.quoted` does not catch the part-read wake text ("[Nobody typed this…"), so `reopen_part_check` accepts a quote from our own wake text.

Misreads the override fixes:
- non-English requests;
- "wind loads on this sign";
- "stress in the pipe wall from the water flowing through it";
- a purpose said in a later message;
- cooling words on CAD sent to the electronics route.

## Integration's (a)-(k)

| Item | Status |
|---|---|
| a, c, d, e | done (c46859c348) |
| b, g | intake + chat WIP |
| f | geometry.py done (feasize WIP); `_go_on_by_itself` open |
| h | ENG-10 + question stop done; ladder / wrap hand-back open |
| i | open (feaeng: nothing committed) |
| j | sendback WIP |
| k | built, not wired (see above) |

Not started:
- integration's 12-agent audit list (not received here);
- the re-audit loop;
- the full suite on the final branch;
- dev-areen live runs.

## Kept routes (no Opus path yet; the shell lead's area, do not delete)

- **FEA shell.** Tools:
  - mid-surface (`cad/midsurface.py`, `shell_pairs.py`);
  - layout and count solve (`engines/shell_plan`, `shell_structure`, `shell_places`, `shell_mesh`);
  - region tools (`engines/gmsh/shell_region_tools`); Opus is asked where a sheet stops (`engines/shell_spot`).

  Review: `shell_quality`, EVEN-1, STRUCT-A, `shell_mark`. Delivery: `shell_writers` (Nastran / FEMAP), `shell_delivery`. The stage's "Mesh as" (`shell_check`) stays the switch.
- **Mixed shell + solid.**
  - Tools: `mixed_mesh`, `mixed_links` (ties), `mixed_run`.
  - Review: solid checks, shell_quality, every tie lands.
  - Delivery: shell + solid files with ties (`fea_assembly_deck`, `shell_writers`).
- **2D plane stress.**
  - Needs an engineer 2D route on gmsh/spec.py 2D (~321-347).
  - Review: a 2D shape check.
  - Delivery: 2D element types in `abaqus_deck`.
  - Note: `early_route` gives "2D plane stress model…" to Opus before the plan step while fea_driver keeps 2D on the builder loop. Fix this in the A wiring, or with `set_route opus_meshes=false`.
- **ECXML thermal / electronics cooling.**
  - Tools over `cad/ingest/ecxml*`, `thermal_view`, `snapgrid/thermal_rules`, `thin_layers`, `snapgrid/runner`, `snappy_multiregion`.
  - Review: `thermal_fidelity`, `snapgrid/results`.
  - Delivery: the multi-region manifest.
- **Analysis decks (bolts, supports, loads).** A deck tool over `model_route`, `fea_assembly_deck`, `abaqus_deck`, with a check that every load and support lands on a face. Today `mesh_as_of` sends a "solid" with a model spec to model_route while the chat treats it as Opus's.
- **Drawings.** No drawing-to-solid pipeline exists. DXF is read as a surface and already goes to Opus. A real drawing needs a new reader.
- **A CFD engine the user named.** Stays a typed override, by policy.

## How we worked (WSL laptop; adapt on the dev box)

- Patch scripts in Python, each replacement asserting exactly one match.
- Lint: `ruff check --select F,E9 src tests/unit`.
- Per-file parallel pytest runner with `xargs -P`. Compare `FAILED` / `ERROR` ids with `comm -23` against the base list.
- `git ls-files -co` lists deleted tracked files: filter with `[ -e "$f" ]` before tar.
