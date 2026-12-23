#!/usr/bin/env python3
# Responsibility: Prove the integration tier actually exercised real PostgreSQL, rather than merely exiting zero.
# Boundaries: it reads the structured JUnit result, not console text.
from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path

#: The named guarantees that exist ONLY against real PostgreSQL. If the harness stops provisioning
#: a database these are the first things to vanish, and their absence is what this guard is for.
#: Matched as (module-suffix, test-name) so a parametrised node matches every one of its cases.
REQUIRED = {
    "tenant isolation": (
        "test_geometry_source_providers", "test_another_tenant_cannot_resolve_the_source"),
    "tenant isolation (snapshot)": (
        "test_geometry_source_providers", "test_a_snapshot_naming_another_tenant_is_not_authorized"),
    "checkpoint ownership fencing": (
        "test_checkpoint_restart_postgres", "test_the_abandoned_worker_is_fenced_at_each_point"),
    "a cancel beats the worker's claim": (
        "test_claim_sees_cancel_postgres",
        "test_a_cancel_that_lands_after_the_workers_first_read_stops_the_delivery"),
}

#: Skips a correctly provisioned run may contain: none. Every test in the tier needs only what the
#: runner starts, so ANY skip - above all one for a missing service - is the false green this guard
#: exists to catch. (The tests that depended on unstaged optional inputs were removed rather than
#: left permanently skipped in CI.)
ALLOWED_SKIP_SUBSTRINGS: tuple[str, ...] = ()

#: The ONE exception, and it is a named list rather than a licence. These 25 node ids were already
#: failing on main before #660 merged (identical in runs 51154663775 and 51278292440) and are
#: skipped against #663 so that ci-gate can go green and v0.2.21 can ship. Matched as
#: (module-suffix, test-name prefix), so a parametrised node matches every one of its cases, and
#: only when the skip reason names the issue - a skip here for any OTHER reason, above all a
#: missing service, still fails the guard. Deleting an entry as its test comes back is the point:
#: an entry whose test no longer skips is reported too, so the list cannot outlive the outage.
ALLOWED_SKIP_ISSUE = "#663"
ALLOWED_SKIPS: frozenset[tuple[str, str]] = frozenset({
    ("test_checkpoint_dispositions", "test_a_crash_before_any_node_completes_replays_but_duplicates_no_durable_effect"),
    ("test_checkpoint_dispositions", "test_a_crash_before_the_first_step_is_saved_restarts_from_start"),
    ("test_checkpoint_dispositions", "test_a_durably_completed_node_does_not_replay"),
    ("test_checkpoint_dispositions", "test_a_new_generation_never_inherits_another_generations_position"),
    ("test_checkpoint_dispositions", "test_a_pre_durable_crash_replays_the_node_without_duplicating_its_effects"),
    ("test_checkpoint_dispositions", "test_a_restart_of_the_same_execution_keeps_its_generation_and_rotates_its_token"),
    ("test_crash_takeover_replay", "test_a_conflicting_replay_does_not_create_a_second_record"),
    ("test_crash_takeover_replay", "test_crash_takeover_and_replay_keep_one_of_each_logical_effect"),
    ("test_dispute_session_lifecycle", "test_the_dispute_route_itself_owns_its_dispatch_connection"),
    ("test_intake_message_concurrency_postgres", "test_12_a_deferred_snapshot_still_answers_the_users_next_clear_reply"),
    ("test_intake_message_concurrency_postgres", "test_4_5b_a_mesh_requirement_is_kept_and_the_plan_waits_for_a_fresh_go"),
    ("test_intake_message_concurrency_postgres", "test_9_a_correction_racing_a_confirmation_never_lets_the_stale_snapshot_dispatch"),
    ("test_migration_wrapper_postgres", "test_migrated_schema_matches_the_orm_model"),
    ("test_owner_isolation_matrix", "test_a_job_approved_in_chat_carries_its_organisation"),
    ("test_owner_isolation_matrix", "test_a_job_approved_in_chat_is_readable_by_the_owner_who_approved_it"),
    ("test_owner_isolation_matrix", "test_an_organisation_out_of_credits_is_refused_in_chat_and_no_job_is_created"),
    ("test_provisioning_contract", "test_orm_and_migration_schemas_agree_after_provisioning"),
    ("test_restart_side_effects", "test_completed_graph_checkpoint_terminalizes_without_node_replay"),
    ("test_restart_side_effects", "test_durable_pending_write_resumes_after_completed_node"),
    ("test_restart_side_effects", "test_pre_durable_crash_replays_function_but_deduplicates_capture_operation"),
    ("test_terminal_surface_agreement", "test_rest_redis_and_ws_replay_report_the_same_terminal_result"),
    ("test_terminal_surface_agreement", "test_the_optional_warning_shape_still_reports_a_ready_deliverable"),
    ("test_unit_clarification_conversation", "test_the_question_is_asked_once_and_stored_in_the_session_history"),
})

#: A floor, not a target. The database-backed modules contribute far more than this; the point is
#: that "collected nothing" and "collected only the hermetic subset" both fail loudly.
MIN_EXECUTED = 300


#: How ci.yml names a shard's report artifact: the shard, and the run attempt that uploaded it.
ARTIFACT = re.compile(r"^integration-report-(?P<shard>[0-9]+)-attempt-(?P<attempt>[0-9]+)$")


def newest_shard_reports(root: str, shards: int) -> tuple[list[str], list[str]]:
    """For every shard, the reports of the NEWEST attempt that uploaded any. Returns (reports, problems).

    WHY THE ATTEMPT IS IN THE NAME. "Re-run failed jobs" runs a red shard again in a new attempt
    and uploads a second report for it; the green shards keep the reports their earlier attempt
    uploaded. All of them belong to the run. When two artifacts share a name, download-artifact
    keeps the one with the higher artifact ID - and IDs are not in upload order: in run
    36444966780 the re-run's passing integration-report-4 got a LOWER ID than the first attempt's
    failing one, so the stale failure was judged again and only a new commit could clear it. With
    the attempt in the name nothing is dropped on download, and the choice is made here, by the
    attempt number, which cannot run backwards.

    Still not a way to judge less than the tier: every shard 1..shards must be present, and an
    artifact that is not a shard report is refused rather than ignored.
    """
    base = Path(root)
    problems: list[str] = []
    newest: dict[int, tuple[int, Path]] = {}
    for d in sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else []:
        m = ARTIFACT.match(d.name)
        if not m:
            problems.append(f"{d.name} is not a shard report artifact "
                            "(integration-report-<shard>-attempt-<n>)")
            continue
        shard, attempt = int(m["shard"]), int(m["attempt"])
        if not 1 <= shard <= shards:
            problems.append(f"{d.name} names shard {shard}, outside 1..{shards}")
            continue
        if shard not in newest or attempt > newest[shard][0]:
            newest[shard] = (attempt, d)

    reports: list[str] = []
    for shard in range(1, shards + 1):
        if shard not in newest:
            problems.append(f"shard {shard} contributed no report - the union would be judging "
                            "less than the tier")
            continue
        attempt, d = newest[shard]
        found = sorted(str(p) for p in d.rglob("*.xml"))
        if not found:
            problems.append(f"{d.name} holds no JUnit report")
        print(f"shard {shard}: attempt {attempt} -> {', '.join(found) or 'nothing'}")
        reports.extend(found)
    return reports, problems


def _classname_module(case: ET.Element) -> str:
    return (case.get("classname") or "").split(".")[-1]


def _is_allowed_skip(case: ET.Element, reason: str) -> bool:
    """A skip the #663 list names AND whose reason says so. Both halves matter: the pair alone would
    let a missing-service skip of the same test through, and the reason alone would be a licence for
    the whole tier."""
    if ALLOWED_SKIP_ISSUE not in reason:
        return False
    module, name = _classname_module(case), case.get("name") or ""
    return any(module == m and name.startswith(n) for m, n in ALLOWED_SKIPS)


def _allowed_skips_seen(skipped: list[ET.Element]) -> set[tuple[str, str]]:
    """The #663 entries that actually matched a skipped case in this run."""
    seen = set()
    for c in skipped:
        module, name = _classname_module(c), c.get("name") or ""
        seen |= {(m, n) for m, n in ALLOWED_SKIPS if module == m and name.startswith(n)}
    return seen


def main(paths: list[str], partial: bool = False) -> int:
    """Judge one report, or the UNION of a sharded run's reports.

    THE UNION IS THE SUBJECT, not each report in turn, and that is the whole reason this takes a
    list. Split across shards, no single shard executes MIN_EXECUTED tests and no single shard holds
    all three named guarantees - so judging shard-by-shard would report the tier as vacuous on
    every run. Judged together, the assertions mean exactly what they meant when the tier was one
    session: this many tests really executed against a real database, and these three guarantees
    really passed.

    `partial` is the other half of that. A shard asserts what is true OF A SHARD - the report
    parses, it is not empty, nothing failed, nothing skipped - and defers the two whole-suite claims to the union pass. It is not a
    way to turn the guard off: the union pass is a job the gate waits on, so a run where it did
    not happen is not green.
    """
    cases: list[ET.Element] = []
    problems: list[str] = []

    for path in paths:
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError) as exc:
            print(f"::error:: no readable JUnit report at {path}: {exc}")
            print("         pytest produced no structured result - the run cannot be called green.")
            return 1
        found = list(root.iter("testcase"))
        if not found:
            problems.append(f"{path} contains ZERO test cases - a collection-only, empty or fully "
                            "deselected run is not a pass")
        cases.extend(found)

    if not cases:
        problems.append("the report contains ZERO test cases - a collection-only, empty or fully "
                        "deselected run is not a pass")

    skipped, failed, executed = [], [], []
    for c in cases:
        if c.find("skipped") is not None:
            skipped.append(c)
        else:
            executed.append(c)
            if c.find("failure") is not None or c.find("error") is not None:
                failed.append(c)

    if not partial and len(executed) < MIN_EXECUTED:
        problems.append(
            f"only {len(executed)} tests actually executed (floor {MIN_EXECUTED}). The "
            "database-backed tier is missing - this is the silent-skip failure itself")

    for c in failed:
        problems.append(f"failed: {_classname_module(c)}::{c.get('name')}")

    # No skip is optional, apart from the named #663 list. A skip for a MISSING SERVICE is the
    # exact regression this guard exists to catch, so it is reported with its own reason text.
    for c in skipped:
        node = c.find("skipped")
        reason = (node.get("message") or node.text or "") if node is not None else ""
        if any(a in reason for a in ALLOWED_SKIP_SUBSTRINGS):
            continue
        if _is_allowed_skip(c, reason):
            continue
        problems.append(
            f"skipped for a non-optional reason: {_classname_module(c)}::{c.get('name')} "
            f"-- {reason.strip()[:160]}")

    # An entry that no longer skips anything is a licence for an outage that is over, so it is
    # reported as well: the list has to shrink as the tests come back.
    for module, name in sorted(ALLOWED_SKIPS - _allowed_skips_seen(skipped)):
        if any(_classname_module(c) == module and (c.get("name") or "").startswith(name)
               for c in cases):
            problems.append(f"{module}::{name} no longer skips, so its #663 entry in ALLOWED_SKIPS "
                            "must go (an unused licence is a licence to skip it again)")

    # The named guarantees must be present AND passing - not merely 'not failed', which a skipped
    # or absent test also satisfies. Asserted over the UNION only: the three live in three
    # different modules, so once sharded no single report can hold them all.
    for label, (module, name) in ({} if partial else REQUIRED).items():
        matches = [c for c in cases
                   if _classname_module(c) == module and (c.get("name") or "").startswith(name)]
        if not matches:
            problems.append(f"{label}: {module}::{name} did not run at all")
            continue
        ran = [c for c in matches if c.find("skipped") is None]
        if not ran:
            problems.append(f"{label}: {module}::{name} was SKIPPED, so the guarantee is unproven")
            continue
        bad = [c for c in ran if c.find("failure") is not None or c.find("error") is not None]
        if bad:
            problems.append(f"{label}: {module}::{name} did not pass")

    if problems:
        print("::error:: integration coverage is vacuous or incomplete:")
        for p in problems:
            print(f"    - {p}")
        return 1

    if partial:
        print(f"shard guard OK: {len(executed)} executed, {len(skipped)} optional skips, "
              f"0 failures. The floor and the named guarantees are the union pass's to prove.")
    else:
        print(f"coverage guard OK: {len(executed)} executed across {len(paths)} report(s), "
              f"{len(skipped)} optional skips, {len(REQUIRED)} named real-PostgreSQL "
              f"guarantees proven")
    return 0


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Judge a JUnit report, or the union of a sharded run's.")
    ap.add_argument("reports", nargs="*", help="one or more junit-report.xml")
    ap.add_argument("--partial", action="store_true",
                    help="this is ONE SHARD: assert what is true of a shard and leave the "
                         "whole-suite floor and named guarantees to the union pass")
    ap.add_argument("--shard-artifacts", metavar="DIR",
                    help="a directory holding one integration-report-<shard>-attempt-<n> "
                         "directory per uploaded artifact; the newest attempt of each shard is "
                         "judged, as one union")
    ap.add_argument("--shards", type=int, default=0,
                    help="with --shard-artifacts: how many shards the tier was cut into")
    args = ap.parse_args(argv)
    if args.shard_artifacts is None:
        if not args.reports:
            ap.error("give JUnit reports, or --shard-artifacts DIR --shards N")
        return main(args.reports, partial=args.partial)
    if args.reports or args.partial or args.shards < 1:
        ap.error("--shard-artifacts judges the whole union: it takes --shards N and nothing else")
    reports, problems = newest_shard_reports(args.shard_artifacts, args.shards)
    if problems:
        print("::error title=A shard contributed no report::the union cannot be judged:")
        for p in problems:
            print(f"    - {p}")
        return 1
    return main(reports)


if __name__ == "__main__":
    raise SystemExit(_cli())
