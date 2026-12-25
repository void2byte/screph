"""Command-line diagnostics for action CV consumer input preparation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from screen_selector.cv.compat_policy import deprecated_cli_alias_policy

from .deterministic import ActionDeterministicCandidateRunner
from .domain.models import ActionCvDiagnostic, ActionCvPlan
from .ingestion.input_builder import ActionCvInputBuilder
from .llm import ActionLlmRequestBuilder
from .runtime import ActionCvPlanRunner


def main(argv: Sequence[str] | None = None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="action-cv-consumer",
        description="Inspect or build action_cv input artifacts for a capture session.",
    )
    parser.add_argument("session_dir", nargs="?", help="Capture session directory")
    parser.add_argument(
        "--session",
        dest="session_dir_option",
        help="Capture session directory, equivalent to the positional argument",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write action_cv artifacts. Omitted by default for a dry-run.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Force diagnostic mode without writing artifacts.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing materialized input frames.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print a machine-readable JSON summary.",
    )
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        help="Return a non-zero exit code when diagnostics contain errors.",
    )
    parser.add_argument(
        "--run-deterministic",
        action="store_true",
        help="After --write, run deterministic click-ROI candidate detection.",
    )
    parser.add_argument(
        "--run-plan",
        help="After --write, execute a JSON ActionCvPlan through the headless pipeline.",
    )
    parser.add_argument(
        "--build-llm-requests",
        action="store_true",
        help="After --write, build disk-backed LLM request JSON files for bundles.",
    )
    parser.add_argument(
        "--import-legacy-automation-context",
        "--legacy-input",
        dest="legacy_input",
        action="store_true",
        help=(
            "Import old automation_context/task_trace inputs. Current runtime "
            "expects top-level action_events.jsonl and action_frame_index.jsonl; "
            "--legacy-input is kept as a compatibility alias."
        ),
    )
    args = parser.parse_args(argv_list)

    session_arg = args.session_dir_option or args.session_dir
    if not session_arg:
        parser.error("session_dir is required")
    if args.run_deterministic and not args.write:
        parser.error("--run-deterministic requires --write")
    if args.run_plan and not args.write:
        parser.error("--run-plan requires --write")
    if args.build_llm_requests and not args.write:
        parser.error("--build-llm-requests requires --write")

    session_dir = Path(session_arg)
    compat_diagnostics = []
    if "--legacy-input" in argv_list:
        policy = deprecated_cli_alias_policy("--legacy-input")
        compat_diagnostics.append(
            ActionCvDiagnostic(
                code="deprecated_cli_alias_used",
                message=(
                    "--legacy-input is deprecated; use "
                    "--import-legacy-automation-context."
                ),
                severity="warning",
                details=policy,
            )
        )
    builder = ActionCvInputBuilder(
        session_dir=session_dir,
        overwrite=bool(args.overwrite),
        allow_legacy_input=bool(args.legacy_input),
        compat_diagnostics=tuple(compat_diagnostics),
    )
    result = builder.build(write_artifacts=bool(args.write and not args.dry_run))
    deterministic_runs = ()
    if args.run_deterministic and not result.dry_run:
        deterministic_runs = ActionDeterministicCandidateRunner(
            session_dir=session_dir,
            layout=result.layout,
        ).run_bundles(result.bundles, write_artifacts=True)
    llm_request_paths = ()
    if args.build_llm_requests and not result.dry_run:
        llm_request_paths = ActionLlmRequestBuilder(
            session_dir=session_dir,
            layout=result.layout,
        ).write_requests(result.bundles)
    plan_run = None
    if args.run_plan and not result.dry_run:
        plan = _load_plan(Path(args.run_plan))
        bundle = _bundle_for_plan(result.bundles, plan)
        if bundle is None:
            parser.error(f"No action bundle found for plan action_id={plan.action_id!r}")
        plan_run = ActionCvPlanRunner(
            session_dir=session_dir,
            layout=result.layout,
        ).run_plan(bundle, plan, write_artifacts=True)

    if args.json:
        payload = result.to_dict()
        if deterministic_runs:
            payload["deterministic_runs"] = [
                item.to_dict() for item in deterministic_runs
            ]
        if llm_request_paths:
            payload["llm_requests"] = [str(path) for path in llm_request_paths]
        if plan_run is not None:
            payload["plan_run"] = plan_run.to_dict()
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_summary(result)
        if deterministic_runs:
            _print_deterministic_summary(deterministic_runs)
        if llm_request_paths:
            print(f"llm_requests: {len(llm_request_paths)}")
        if plan_run is not None:
            _print_plan_summary(plan_run)

    if args.fail_on_error and result.has_errors:
        return 1
    return 0


def _print_summary(result) -> None:
    stats = result.stats
    mode = "dry-run" if result.dry_run else "write"
    diagnostic_counts = stats["diagnostics_by_severity"]
    print(f"Action CV input {mode}")
    print(f"session: {result.session_dir}")
    print(f"action_cv: {result.layout.root}")
    print(
        "actions: {actions}, frames: {frames}, durable/planned: {durable}".format(
            actions=stats["actions_total"],
            frames=stats["frame_refs_total"],
            durable=stats["durable_frames_total"],
        )
    )
    print(
        "diagnostics: errors={errors}, warnings={warnings}, info={info}".format(
            errors=diagnostic_counts.get("error", 0),
            warnings=diagnostic_counts.get("warning", 0),
            info=diagnostic_counts.get("info", 0),
        )
    )


def _print_deterministic_summary(results) -> None:
    candidate_count = sum(len(result.candidates) for result in results)
    failed_count = sum(1 for result in results if result.run.status.startswith("failed"))
    print(
        "deterministic: runs={runs}, candidates={candidates}, failed={failed}".format(
            runs=len(results),
            candidates=candidate_count,
            failed=failed_count,
        )
    )


def _print_plan_summary(result) -> None:
    print(
        "plan: action={action}, status={status}, candidates={candidates}".format(
            action=result.bundle.action_id,
            status=result.run.status,
            candidates=len(result.candidates),
        )
    )


def _load_plan(path: Path) -> ActionCvPlan:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Plan JSON must contain an object: {path}")
    return ActionCvPlan.from_dict(payload)


def _bundle_for_plan(bundles, plan: ActionCvPlan):
    if plan.action_id:
        for bundle in bundles:
            if bundle.action_id == plan.action_id:
                return bundle
        return None
    return bundles[0] if bundles else None


if __name__ == "__main__":
    raise SystemExit(main())
