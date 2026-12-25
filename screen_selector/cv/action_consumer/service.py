"""Session-level orchestration helpers for Action CV consumer runs."""

from __future__ import annotations

import logging
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .deterministic import (
    ActionDeterministicCandidateRunner,
    ActionDeterministicRunResult,
)
from .deterministic.roi import ActionRoiConfig
from .domain.manifests import ActionCvArtifactLayout
from .exports.automation_context import ActionCvAutomationContextEnricher
from .ingestion.input_builder import ActionCvInputBuilder, ActionCvInputBuildResult
from .llm import (
    ActionLlmPlanResponseParser,
    ActionLlmRequestBuilder,
    build_action_cv_method_catalog,
)
from .llm import (
    ActionLlmClient,
    ActionLlmPlanningQueue,
    ActionLlmPlanningQueueResult,
    create_action_cv_litellm_client,
)
from .runtime import ActionCvPlanRunner, ActionCvPlanRunResult
from .runtime import ActionCvPlanRunnerConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ActionCvConsumerRunConfig:
    write_artifacts: bool = True
    overwrite_input: bool = False
    run_deterministic: bool = False
    build_llm_requests: bool = False
    run_llm_planning: bool = False
    execute_llm_plans: bool = False
    cache_llm_responses_on_disk: bool = True
    method_catalog_profile: str = "safe_local"
    image_privacy_mode: str = "roi_only"
    max_images_per_action: int = 3
    llm_response_contract: str = "object_descriptor"
    descriptor_detail_level: str = "normal"
    include_future_search_recommendation: bool = True
    include_alternative_methods: bool = True
    require_review_default: bool = True
    roi_hint_size_px: int = 192
    redaction_padding_px: int = 16
    llm_queue_retry_count: int = 0
    action_ids: tuple[str, ...] = ()
    allow_legacy_input: bool = False
    cv_mode: str = "general"


@dataclass(frozen=True)
class ActionCvConsumerRunResult:
    session_dir: Path
    input_result: ActionCvInputBuildResult
    deterministic_runs: tuple[ActionDeterministicRunResult, ...] = ()
    llm_request_paths: tuple[Path, ...] = ()
    llm_planning: ActionLlmPlanningQueueResult | None = None
    llm_plan_runs: tuple[ActionCvPlanRunResult, ...] = ()

    @property
    def stats(self) -> dict[str, Any]:
        stats = dict(self.input_result.stats)
        stats["deterministic_runs_total"] = len(self.deterministic_runs)
        stats["deterministic_candidates_total"] = sum(
            len(run.candidates) for run in self.deterministic_runs
        )
        stats["llm_requests_total"] = len(self.llm_request_paths)
        if self.llm_planning is not None:
            stats["llm_planning"] = self.llm_planning.stats
            stats["llm_plans_total"] = self.llm_planning.stats.get("plans_total", 0)
        else:
            stats["llm_plans_total"] = 0
        stats["llm_plan_runs_total"] = len(self.llm_plan_runs)
        stats["llm_plan_candidates_total"] = sum(
            len(run.candidates) for run in self.llm_plan_runs
        )
        return stats

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_dir": str(self.session_dir),
            "action_cv_dir": str(self.input_result.layout.root),
            "input": self.input_result.to_dict(),
            "deterministic_runs": [
                result.to_dict() for result in self.deterministic_runs
            ],
            "llm_requests": [str(path) for path in self.llm_request_paths],
            "llm_planning": (
                self.llm_planning.to_dict() if self.llm_planning is not None else None
            ),
            "llm_plan_runs": [result.to_dict() for result in self.llm_plan_runs],
            "stats": self.stats,
        }


def run_action_cv_consumer_session(
    session_dir: str | Path,
    *,
    config: ActionCvConsumerRunConfig | None = None,
    settings_manager=None,
    frame_provider=None,
    llm_client: ActionLlmClient | None = None,
    cancel_requested: Callable[[], bool] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> ActionCvConsumerRunResult:
    """Build derivative Action CV artifacts for one capture session."""

    run_config = config or ActionCvConsumerRunConfig()
    resolved_session_dir = Path(session_dir)
    logger.info(
        "Action CV consumer session starting: session_dir=%s config=%s frame_provider=%s llm_client=%s",
        resolved_session_dir,
        _config_log_payload(run_config),
        type(frame_provider).__name__ if frame_provider is not None else "",
        type(llm_client).__name__ if llm_client is not None else "",
    )
    if run_config.write_artifacts and run_config.overwrite_input:
        removed_root = reset_action_cv_artifacts(resolved_session_dir)
        logger.info(
            "Action CV previous artifacts reset before overwrite run: session_dir=%s action_cv_dir=%s removed=%s",
            resolved_session_dir,
            ActionCvArtifactLayout.for_recording(resolved_session_dir).root,
            removed_root,
        )
    _emit_progress(progress_callback, resolved_session_dir, "indexing")
    input_result = ActionCvInputBuilder(
        resolved_session_dir,
        frame_provider=frame_provider,
        overwrite=bool(run_config.overwrite_input),
        allow_legacy_input=bool(run_config.allow_legacy_input),
    ).build(write_artifacts=bool(run_config.write_artifacts))
    logger.info(
        "Action CV input ready: session_dir=%s stats=%s diagnostics=%s",
        resolved_session_dir,
        input_result.stats,
        _diagnostic_counts(input_result.diagnostics),
    )
    target_action_ids = frozenset(
        str(action_id or "").strip()
        for action_id in tuple(run_config.action_ids or ())
        if str(action_id or "").strip()
    )
    target_bundles = tuple(
        bundle
        for bundle in input_result.bundles
        if not target_action_ids or bundle.action_id in target_action_ids
    )
    logger.info(
        "Action CV target bundles selected: session_dir=%s target_actions=%s/%s action_ids=%s",
        resolved_session_dir,
        len(target_bundles),
        len(input_result.bundles),
        sorted(target_action_ids),
    )
    _emit_progress(
        progress_callback,
        resolved_session_dir,
        "input_ready",
        actions_total=len(target_bundles),
        source_actions_total=len(input_result.bundles),
        target_action_ids=sorted(target_action_ids),
        frame_refs_total=input_result.stats.get("frame_refs_total", 0),
    )

    deterministic_runs: tuple[ActionDeterministicRunResult, ...] = ()
    if run_config.run_deterministic and not input_result.dry_run:
        logger.info(
            "Action CV deterministic pass starting: session_dir=%s actions_total=%s",
            resolved_session_dir,
            len(target_bundles),
        )
        _emit_progress(
            progress_callback,
            resolved_session_dir,
            "deterministic_started",
            actions_total=len(target_bundles),
            target_action_ids=sorted(target_action_ids),
        )
        deterministic_runs = ActionDeterministicCandidateRunner(
            resolved_session_dir,
            input_result.layout,
        ).run_bundles(target_bundles, write_artifacts=True)
        _emit_progress(
            progress_callback,
            resolved_session_dir,
            "deterministic_finished",
            actions_total=len(target_bundles),
            target_action_ids=sorted(target_action_ids),
            runs_total=len(deterministic_runs),
            candidates_total=sum(len(run.candidates) for run in deterministic_runs),
        )
        logger.info(
            "Action CV deterministic pass finished: session_dir=%s runs_total=%s candidates_total=%s",
            resolved_session_dir,
            len(deterministic_runs),
            sum(len(run.candidates) for run in deterministic_runs),
        )

    llm_request_paths: tuple[Path, ...] = ()
    catalog = build_action_cv_method_catalog(
        cv_mode=run_config.cv_mode,
        profile=run_config.method_catalog_profile,
    )
    request_builder = ActionLlmRequestBuilder(
        resolved_session_dir,
        input_result.layout,
        catalog=catalog,
        cv_mode=run_config.cv_mode,
        image_privacy_mode=run_config.image_privacy_mode,
        max_images_per_action=max(1, int(run_config.max_images_per_action)),
        roi_config=ActionRoiConfig(
            size_px=max(32, int(run_config.roi_hint_size_px)),
        ),
        redaction_padding_px=max(0, int(run_config.redaction_padding_px)),
        response_contract=run_config.llm_response_contract,
        descriptor_detail_level=run_config.descriptor_detail_level,
        include_future_search_recommendation=bool(
            run_config.include_future_search_recommendation
        ),
        include_alternative_methods=bool(run_config.include_alternative_methods),
        require_review_default=bool(run_config.require_review_default),
    )

    if run_config.build_llm_requests and not input_result.dry_run:
        logger.info(
            "Action CV LLM request build starting: session_dir=%s actions_total=%s privacy=%s catalog=%s max_images=%s",
            resolved_session_dir,
            len(target_bundles),
            run_config.image_privacy_mode,
            run_config.method_catalog_profile,
            run_config.max_images_per_action,
        )
        llm_request_paths = request_builder.write_requests(target_bundles)
        _emit_progress(
            progress_callback,
            resolved_session_dir,
            "llm_requests_ready",
            actions_total=len(target_bundles),
            target_action_ids=sorted(target_action_ids),
            requests_total=len(llm_request_paths),
        )
        logger.info(
            "Action CV LLM request build finished: session_dir=%s requests_total=%s",
            resolved_session_dir,
            len(llm_request_paths),
        )

    llm_planning = None
    llm_plan_runs: tuple[ActionCvPlanRunResult, ...] = ()
    if run_config.run_llm_planning and not input_result.dry_run:
        logger.info(
            "Action CV LLM planning starting: session_dir=%s actions_total=%s cache=%s retry_count=%s",
            resolved_session_dir,
            len(target_bundles),
            run_config.cache_llm_responses_on_disk,
            run_config.llm_queue_retry_count,
        )
        _emit_progress(
            progress_callback,
            resolved_session_dir,
            "llm_planning_started",
            actions_total=len(target_bundles),
            target_action_ids=sorted(target_action_ids),
        )
        client = llm_client or create_action_cv_litellm_client(
            settings_manager=settings_manager,
            layout_root=input_result.layout.root,
        )
        client_id_getter = getattr(client, "client_id", None)
        client_id = client_id_getter() if callable(client_id_getter) else ""
        llm_planning = ActionLlmPlanningQueue(
            resolved_session_dir,
            input_result.layout,
            client,
            request_builder=request_builder,
            parser=ActionLlmPlanResponseParser(
                catalog=catalog,
                response_contract=run_config.llm_response_contract,
                cv_mode=run_config.cv_mode,
            ),
            client_id=client_id,
            use_cache=bool(run_config.cache_llm_responses_on_disk),
            retry_count=max(0, int(run_config.llm_queue_retry_count)),
        ).run(
            target_bundles,
            cancel_requested=cancel_requested,
            progress_callback=lambda payload: _emit_progress(
                progress_callback,
                resolved_session_dir,
                str(payload.get("event") or "llm_progress"),
                **{
                    key: value
                    for key, value in payload.items()
                    if key != "event"
                },
            ),
        )
        _emit_progress(
            progress_callback,
            resolved_session_dir,
            "llm_planning_finished",
            actions_total=len(target_bundles),
            target_action_ids=sorted(target_action_ids),
            plans_total=llm_planning.stats.get("plans_total", 0),
        )
        logger.info(
            "Action CV LLM planning finished: session_dir=%s stats=%s diagnostics=%s",
            resolved_session_dir,
            llm_planning.stats,
            _diagnostic_counts(llm_planning.diagnostics),
        )
        if run_config.execute_llm_plans:
            runner = ActionCvPlanRunner(
                resolved_session_dir,
                input_result.layout,
                config=ActionCvPlanRunnerConfig(cv_mode=run_config.cv_mode),
            )
            runs = []
            executable_items = tuple(item for item in llm_planning.items if item.plan is not None)
            logger.info(
                "Action CV LLM plan execution starting: session_dir=%s executable_plans=%s",
                resolved_session_dir,
                len(executable_items),
            )
            for index, item in enumerate(executable_items, start=1):
                if item.plan is None:
                    continue
                if cancel_requested is not None and cancel_requested():
                    _emit_progress(
                        progress_callback,
                        resolved_session_dir,
                        "plan_run_cancelled",
                        action_id=item.bundle.action_id,
                        action_index=index,
                        actions_done=index - 1,
                        actions_total=len(executable_items),
                    )
                    break
                _emit_progress(
                    progress_callback,
                    resolved_session_dir,
                    "plan_run_started",
                    action_id=item.bundle.action_id,
                    action_index=index,
                    actions_done=index - 1,
                    actions_total=len(executable_items),
                )
                runs.append(
                    runner.run_plan(
                        item.bundle,
                        item.plan,
                        write_artifacts=True,
                    )
                )
                _emit_progress(
                    progress_callback,
                    resolved_session_dir,
                    "plan_run_finished",
                    action_id=item.bundle.action_id,
                    action_index=index,
                    actions_done=index,
                    actions_total=len(executable_items),
                    status=runs[-1].run.status,
                    candidates_total=len(runs[-1].candidates),
                )
            llm_plan_runs = tuple(runs)
            logger.info(
                "Action CV LLM plan execution finished: session_dir=%s runs_total=%s candidates_total=%s",
                resolved_session_dir,
                len(llm_plan_runs),
                sum(len(run.candidates) for run in llm_plan_runs),
            )

    if run_config.write_artifacts and not input_result.dry_run:
        from .ui.status_model import build_action_cv_status

        status = build_action_cv_status(resolved_session_dir, write_projection=True)
        _emit_progress(
            progress_callback,
            resolved_session_dir,
            "status_projection",
            status_projection=status.to_dict(),
        )
        logger.info(
            "Action CV status projection written: session_dir=%s status=%s actions=%s review=%s failed=%s",
            resolved_session_dir,
            status.status,
            status.actions_total,
            status.review_total,
            status.failed_total,
        )

    result = ActionCvConsumerRunResult(
        session_dir=resolved_session_dir,
        input_result=input_result,
        deterministic_runs=deterministic_runs,
        llm_request_paths=llm_request_paths,
        llm_planning=llm_planning,
        llm_plan_runs=llm_plan_runs,
    )
    logger.info(
        "Action CV consumer session finished: session_dir=%s stats=%s",
        resolved_session_dir,
        result.stats,
    )
    return result


def reset_action_cv_artifacts(session_dir: str | Path) -> bool:
    """Atomically detach Action CV artifacts from sibling automation context."""

    session_path = Path(session_dir).resolve()
    layout = ActionCvArtifactLayout.for_recording(session_path)
    action_cv_root = layout.root.resolve()
    if action_cv_root.name != "action_cv" or action_cv_root.parent != session_path:
        raise ValueError(
            f"Refusing to remove unexpected Action CV path: {action_cv_root}"
        )
    clear_plan = ActionCvAutomationContextEnricher(layout).prepare_clear()
    if not action_cv_root.exists():
        clear_plan.apply()
        return False

    tombstone = session_path / f".action_cv.reset-{uuid.uuid4().hex}"
    if tombstone.exists():
        raise RuntimeError(f"Unexpected Action CV reset path already exists: {tombstone}")

    os.replace(action_cv_root, tombstone)
    try:
        clear_plan.apply()
    except Exception:
        rollback_errors: list[str] = []
        try:
            if tombstone.exists() and not action_cv_root.exists():
                os.replace(tombstone, action_cv_root)
        except Exception as rollback_exc:
            rollback_errors.append(f"action_cv: {rollback_exc}")
        if rollback_errors:
            raise RuntimeError(
                "Action CV reset failed and rollback was incomplete: "
                + "; ".join(rollback_errors)
            )
        raise
    try:
        shutil.rmtree(tombstone)
    except Exception as exc:
        # Deletion may already be partial, so restoring the old downstream
        # references would make automation_context point at an unreliable
        # Action CV tree. Keep the canonical path detached and the context
        # cleared; the tombstone is deliberately recoverable/inspectable.
        raise RuntimeError(
            "Action CV was detached and automation_context was cleared, "
            f"but cleanup of {tombstone} failed: {exc}"
        ) from exc
    return True


def _emit_progress(
    progress_callback: Callable[[dict[str, Any]], None] | None,
    session_dir: Path,
    event: str,
    **payload: Any,
) -> None:
    if progress_callback is None:
        return
    message = {
        "event": str(event or "progress"),
        "session_dir": str(session_dir),
    }
    message.update(payload)
    try:
        progress_callback(message)
    except Exception:
        return


def _config_log_payload(config: ActionCvConsumerRunConfig) -> dict[str, Any]:
    return {
        "write_artifacts": config.write_artifacts,
        "overwrite_input": config.overwrite_input,
        "run_deterministic": config.run_deterministic,
        "build_llm_requests": config.build_llm_requests,
        "run_llm_planning": config.run_llm_planning,
        "execute_llm_plans": config.execute_llm_plans,
        "cache_llm_responses_on_disk": config.cache_llm_responses_on_disk,
        "method_catalog_profile": config.method_catalog_profile,
        "image_privacy_mode": config.image_privacy_mode,
        "max_images_per_action": config.max_images_per_action,
        "llm_response_contract": config.llm_response_contract,
        "descriptor_detail_level": config.descriptor_detail_level,
        "include_future_search_recommendation": (
            config.include_future_search_recommendation
        ),
        "include_alternative_methods": config.include_alternative_methods,
        "require_review_default": config.require_review_default,
        "roi_hint_size_px": config.roi_hint_size_px,
        "redaction_padding_px": config.redaction_padding_px,
        "llm_queue_retry_count": config.llm_queue_retry_count,
        "action_ids": list(config.action_ids),
        "allow_legacy_input": config.allow_legacy_input,
        "cv_mode": config.cv_mode,
    }


def _diagnostic_counts(diagnostics: tuple[Any, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for diagnostic in diagnostics:
        severity = str(getattr(diagnostic, "severity", "warning") or "warning")
        counts[severity] = counts.get(severity, 0) + 1
    return counts
