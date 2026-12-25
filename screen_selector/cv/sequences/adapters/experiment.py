"""Exploratory comparison over existing immutable temporal runs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import math
from typing import Protocol

from screen_selector.cv.result_store.temporal_store import (
    TemporalRunIndexUnavailableError,
)
from screen_selector.cv.temporal.output_schema import TemporalOutputSchema

from ..contracts import (
    SequenceBaselineRef,
    SequenceContext,
    SequenceFramePairRef,
    SequenceOutputChannelPage,
    SequenceOutputComparisonRow,
    SequenceOutputPresentation,
    SequenceOutputViewKind,
    SequencePlotPoint,
    SequencePlotSeries,
    SequencePresentationStatus,
    SequenceResultPresentation,
    SequenceRunComparison,
    SequenceRunDetail,
    SequenceSampleComparison,
    SequenceSampleComparisonValue,
    SequenceSelection,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
)
from ..experiment_manifest import (
    SequenceExperimentManifest,
    SequenceExperimentOutputContractRef,
    SequenceExperimentRunRef,
    SequenceExperimentSelectionRef,
)
from screph_process.messages import translate


class SequenceExperimentQueryLike(Protocol):
    def validate_context_experiment_run(
        self, context: SequenceContext, run_ref: SequenceExperimentRunRef,
        *, selected_frame: int | None = None, output_kind: str = "",
    ) -> object: ...

    def get_context_run_detail(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceRunDetail: ...

    def get_context_output_channel_page(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> SequenceOutputChannelPage: ...

    def get_context_output_schemas(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> tuple[TemporalOutputSchema, ...]: ...

    def query_context_presentation(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        max_points: int = 200,
        viewport: tuple[int, int] | None = None,
        selection: SequenceSelection | None = None,
    ) -> SequenceResultPresentation: ...


class SequenceExperimentAdapter:
    """Pins refs and compares bounded catalog projections without persistence."""

    def __init__(
        self,
        run_query: SequenceExperimentQueryLike,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._run_query = run_query
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def pin_baseline(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceBaselineRef:
        detail = self._run_query.get_context_run_detail(context, run_id)
        if detail.stale:
            raise ValueError("A stale run cannot be pinned as baseline.")
        if detail.status != "completed":
            raise ValueError(
                "Only an immutable completed run can be pinned as baseline."
            )
        if not detail.input_snapshot_hash:
            raise ValueError(
                "Baseline run has no reproducible input snapshot hash."
            )
        return SequenceBaselineRef(
            project_ref=context.project_ref,
            project_revision=context.project_revision,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            run_id=detail.run_id,
            input_snapshot_hash=detail.input_snapshot_hash,
        )

    def compare_runs(
        self,
        context: SequenceContext,
        baseline_ref: SequenceBaselineRef,
        candidate_run_id: str,
        *,
        limit: int = 200,
    ) -> SequenceRunComparison:
        candidate_id = str(candidate_run_id or "").strip()
        if not candidate_id:
            raise ValueError("candidate_run_id must not be empty.")
        if not baseline_ref.matches_context(context):
            return self._unavailable(
                baseline_ref,
                candidate_id,
                issue_code="sequence_compare_context_mismatch",
                message=(
                    translate(
                        "CVMessages",
                        "Baseline принадлежит другому project/timeline revision.",
                    )
                ),
            )

        try:
            baseline = self._run_query.get_context_run_detail(
                context,
                baseline_ref.run_id,
            )
            candidate = self._run_query.get_context_run_detail(
                context,
                candidate_id,
            )
        except LookupError as exc:
            return self._unavailable(
                baseline_ref,
                candidate_id,
                issue_code="sequence_compare_run_unavailable",
                message=translate(
                    "CVMessages",
                    "Run недоступен в текущем context ({exc}).",
                ).format(exc=exc),
            )
        except Exception as exc:
            return self._failed(
                baseline_ref,
                candidate_id,
                message=translate(
                    "CVMessages",
                    "Не удалось прочитать run metadata ({exc}).",
                ).format(exc=exc),
            )

        if baseline.run_id == candidate.run_id:
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.IDLE,
                input_compatible=True,
                issue_codes=("sequence_compare_candidate_is_baseline",),
                message=translate("CVMessages", "Выберите другой run для сравнения с baseline."),
            )
        if baseline.stale or candidate.stale:
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.UNAVAILABLE,
                input_compatible=False,
                issue_codes=("sequence_compare_stale_run",),
                message=translate("CVMessages", "Stale run нельзя использовать для сравнения."),
            )
        if (
            baseline.input_snapshot_hash
            != baseline_ref.input_snapshot_hash
        ):
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.UNAVAILABLE,
                input_compatible=False,
                issue_codes=("sequence_compare_baseline_identity_changed",),
                message=translate(
                    "CVMessages",
                    "Immutable baseline identity не совпадает с pinned ref.",
                ),
            )
        if (
            not candidate.input_snapshot_hash
            or candidate.input_snapshot_hash
            != baseline_ref.input_snapshot_hash
        ):
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.UNAVAILABLE,
                input_compatible=False,
                issue_codes=("sequence_compare_input_snapshot_mismatch",),
                message=(
                    translate(
                        "CVMessages",
                        "Runs имеют разные frozen input snapshots; A/B diff заблокирован.",
                    )
                ),
            )
        if baseline.status != "completed":
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.UNAVAILABLE,
                input_compatible=True,
                issue_codes=("sequence_compare_baseline_not_completed",),
                message=translate("CVMessages", "Pinned baseline больше не является completed run."),
            )
        if candidate.status in {"created", "running"}:
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.LOADING,
                input_compatible=True,
                issue_codes=("sequence_compare_candidate_not_terminal",),
                message=translate("CVMessages", "Candidate run ещё не достиг terminal commit."),
            )
        if candidate.status not in {
            "completed",
            "partial",
            "cancelled",
            "failed",
        }:
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.UNAVAILABLE,
                input_compatible=True,
                issue_codes=("sequence_compare_candidate_status_unsupported",),
                message=(
                    translate(
                        "CVMessages",
                        "Candidate status {status!r} не поддерживает immutable comparison.",
                    ).format(status=candidate.status)
                ),
            )

        page_limit = max(1, min(int(limit), 200))
        try:
            baseline_page = self._run_query.get_context_output_channel_page(
                context,
                baseline.run_id,
                limit=page_limit,
            )
            candidate_page = self._run_query.get_context_output_channel_page(
                context,
                candidate.run_id,
                limit=page_limit,
            )
            baseline_schemas = self._schema_map(
                self._run_query.get_context_output_schemas(
                    context,
                    baseline.run_id,
                )
            )
            candidate_schemas = self._schema_map(
                self._run_query.get_context_output_schemas(
                    context,
                    candidate.run_id,
                )
            )
        except (TemporalRunIndexUnavailableError, LookupError) as exc:
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.UNAVAILABLE,
                input_compatible=True,
                issue_codes=("sequence_compare_catalog_unavailable",),
                message=translate(
                    "CVMessages",
                    "Bounded result catalog недоступен ({exc}).",
                ).format(exc=exc),
            )
        except Exception as exc:
            return self._result(
                baseline_ref,
                candidate,
                baseline=baseline,
                status=SequencePresentationStatus.FAILED,
                input_compatible=True,
                issue_codes=("sequence_compare_query_failed",),
                message=translate(
                    "CVMessages",
                    "Ошибка bounded compare query ({exc}).",
                ).format(exc=exc),
            )

        baseline_rows = {
            item.output_kind: item for item in baseline_page.items
        }
        candidate_rows = {
            item.output_kind: item for item in candidate_page.items
        }
        output_rows: list[SequenceOutputComparisonRow] = []
        for output_kind in sorted(set(baseline_rows) | set(candidate_rows)):
            baseline_row = baseline_rows.get(output_kind)
            candidate_row = candidate_rows.get(output_kind)
            baseline_schema = baseline_schemas.get(output_kind)
            candidate_schema = candidate_schemas.get(output_kind)
            row_issues: list[str] = []
            if baseline_row is None:
                row_issues.append(
                    "sequence_compare_output_missing_from_baseline"
                )
            if candidate_row is None:
                row_issues.append(
                    "sequence_compare_output_missing_from_candidate"
                )
            if baseline_schema is None:
                row_issues.append(
                    "sequence_compare_baseline_schema_unavailable"
                )
            if candidate_schema is None:
                row_issues.append(
                    "sequence_compare_candidate_schema_unavailable"
                )
            schema_compatible = bool(
                baseline_schema is not None
                and candidate_schema is not None
                and baseline_schema == candidate_schema
            )
            if (
                baseline_schema is not None
                and candidate_schema is not None
                and not schema_compatible
            ):
                row_issues.append("sequence_compare_output_schema_mismatch")
            if not schema_compatible:
                row_status = SequencePresentationStatus.UNAVAILABLE
            elif baseline_row is None or candidate_row is None:
                row_status = SequencePresentationStatus.PARTIAL
            else:
                row_status = SequencePresentationStatus.READY
            output_rows.append(
                SequenceOutputComparisonRow(
                    output_kind=output_kind,
                    status=row_status,
                    schema_compatible=schema_compatible,
                    baseline=baseline_row,
                    candidate=candidate_row,
                    baseline_schema_version=(
                        baseline_schema.schema_version
                        if baseline_schema is not None
                        else ""
                    ),
                    candidate_schema_version=(
                        candidate_schema.schema_version
                        if candidate_schema is not None
                        else ""
                    ),
                    issue_codes=tuple(row_issues),
                )
            )

        issues: list[str] = []
        if baseline_page.next_cursor or candidate_page.next_cursor:
            issues.append("sequence_compare_output_catalog_truncated")
        issues.extend(
            issue_code
            for row in output_rows
            for issue_code in row.issue_codes
        )
        issues = list(dict.fromkeys(issues))
        if not output_rows:
            status = SequencePresentationStatus.EMPTY
            message = translate(
                "CVMessages",
                "В result catalogs нет output channels для сравнения.",
            )
        elif all(
            item.status is SequencePresentationStatus.UNAVAILABLE
            for item in output_rows
        ):
            status = SequencePresentationStatus.UNAVAILABLE
            message = translate("CVMessages", "Нет output channels с совместимой persisted schema.")
        elif (
            candidate.status != "completed"
            or issues
            or any(
                item.status is not SequencePresentationStatus.READY
                for item in output_rows
            )
        ):
            status = SequencePresentationStatus.PARTIAL
            message = (
                translate(
                    "CVMessages",
                    "Показан только совместимый bounded slice; сравнение exploratory и не "
                    "является qualification record.",
                )
            )
        else:
            status = SequencePresentationStatus.READY
            message = (
                "Exact-input schema-compatible exploratory comparison."
            )
        return self._result(
            baseline_ref,
            candidate,
            baseline=baseline,
            status=status,
            input_compatible=True,
            output_rows=tuple(output_rows),
            issue_codes=tuple(issues),
            message=message,
        )

    def compare_selected_input(
        self,
        context: SequenceContext,
        baseline_ref: SequenceBaselineRef,
        run_comparison: SequenceRunComparison,
        selection: SequenceSelection,
        candidate_presentation: SequenceResultPresentation,
    ) -> SequenceSampleComparison | None:
        """Compare one exact selected input without widening the indexed read."""

        if not isinstance(run_comparison, SequenceRunComparison):
            raise TypeError(
                "run_comparison must be a SequenceRunComparison."
            )
        if not isinstance(selection, SequenceSelection):
            raise TypeError("selection must be a SequenceSelection.")
        if not isinstance(
            candidate_presentation,
            SequenceResultPresentation,
        ):
            raise TypeError(
                "candidate_presentation must be a "
                "SequenceResultPresentation."
            )
        candidate_output = candidate_presentation.output_presentation
        if candidate_output is None:
            return None
        candidate_id = run_comparison.candidate_run_id
        if (
            candidate_presentation.context_digest != context.digest
            or candidate_presentation.run_id != candidate_id
            or selection.context_digest != context.digest
            or selection.run_id != candidate_id
        ):
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=("sequence_compare_sample_identity_mismatch",),
                message=(
                    "Selected presentation belongs to another context or run."
                ),
            )
        if (
            not baseline_ref.matches_context(context)
            or run_comparison.baseline_ref != baseline_ref
            or not run_comparison.input_compatible
        ):
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=("sequence_compare_sample_input_mismatch",),
                message=(
                    "Per-sample diff requires the exact pinned frozen input."
                ),
            )
        aggregate_row = next(
            (
                row
                for row in run_comparison.output_rows
                if row.output_kind == candidate_output.output_kind
            ),
            None,
        )
        if aggregate_row is None or not aggregate_row.schema_compatible:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "sequence_compare_sample_schema_unavailable",
                ),
                message=(
                    "Selected output has no exact compatible persisted schema."
                ),
            )
        if candidate_output.view_kind is SequenceOutputViewKind.TRAJECTORY:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "sequence_compare_sample_trajectory_unsupported",
                ),
                message=(
                    "Generic trajectory subtraction is unavailable without "
                    "an explicit trajectory comparison capability."
                ),
            )
        getter = getattr(
            self._run_query,
            "query_context_presentation",
            None,
        )
        if not callable(getter):
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "sequence_compare_sample_query_unavailable",
                ),
                message="Bounded sample query is not connected.",
            )
        baseline_selection = replace(
            selection,
            run_id=baseline_ref.run_id,
            sequence_number=-1,
            observation_ref="",
            output_kind=candidate_output.output_kind,
            entity_ref="",
            issue_code="",
        )
        viewport = (
            candidate_presentation.viewport_start,
            candidate_presentation.viewport_end,
        )
        budget = min(
            1000,
            max(1, viewport[1] - viewport[0] + 1),
        )
        try:
            baseline_presentation = getter(
                context,
                baseline_ref.run_id,
                max_points=budget,
                viewport=viewport,
                selection=baseline_selection,
            )
        except (TemporalRunIndexUnavailableError, LookupError) as exc:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "sequence_compare_sample_baseline_unavailable",
                ),
                message=translate(
                    "CVMessages",
                    "Baseline bounded sample недоступен ({exc}).",
                ).format(exc=exc),
            )
        except Exception as exc:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.FAILED,
                issue_codes=("sequence_compare_sample_query_failed",),
                message=translate(
                    "CVMessages",
                    "Ошибка bounded sample compare ({exc}).",
                ).format(exc=exc),
            )
        baseline_output = baseline_presentation.output_presentation
        if baseline_output is None:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "sequence_compare_sample_baseline_output_unavailable",
                ),
                message=(
                    "Baseline did not publish the selected typed output."
                ),
            )
        contract_issues = _sample_contract_issues(
            baseline_output,
            candidate_output,
        )
        if contract_issues:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=contract_issues,
                message=(
                    "Baseline/candidate selected outputs have incompatible "
                    "schema, units, coordinates, clock or input alignment."
                ),
            )
        if baseline_output.status in {
            SequencePresentationStatus.UNAVAILABLE,
            SequencePresentationStatus.FAILED,
        }:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "sequence_compare_sample_baseline_projection_invalid",
                    *baseline_output.issue_codes,
                ),
                message=baseline_output.message,
            )
        if candidate_output.status in {
            SequencePresentationStatus.UNAVAILABLE,
            SequencePresentationStatus.FAILED,
        }:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=(
                    "sequence_compare_sample_candidate_projection_invalid",
                    *candidate_output.issue_codes,
                ),
                message=candidate_output.message,
            )

        values, value_issues, ambiguous = _sample_values(
            baseline_output,
            candidate_output,
        )
        if ambiguous:
            return _sample_comparison_result(
                baseline_ref,
                candidate_id,
                candidate_output,
                status=SequencePresentationStatus.UNAVAILABLE,
                issue_codes=value_issues,
                message=(
                    "Selected output contains multiple unkeyed rows; "
                    "generic A/B pairing would be ambiguous."
                ),
            )
        issues = list(value_issues)
        delta_series: tuple[SequencePlotSeries, ...] = ()
        if candidate_output.view_kind is SequenceOutputViewKind.PLOT:
            delta_series, series_issues, series_ambiguous = (
                _sample_delta_series(
                    baseline_output,
                    candidate_output,
                )
            )
            issues.extend(series_issues)
            if series_ambiguous:
                return _sample_comparison_result(
                    baseline_ref,
                    candidate_id,
                    candidate_output,
                    status=SequencePresentationStatus.UNAVAILABLE,
                    values=values,
                    issue_codes=tuple(dict.fromkeys(issues)),
                    message=(
                        "Plot contains duplicate or incompatible sample keys; "
                        "delta is ambiguous."
                    ),
                )

        issues.extend(
            (
                "sequence_compare_sample_baseline_partial"
                if baseline_output.status
                is SequencePresentationStatus.PARTIAL
                else "",
                "sequence_compare_sample_candidate_partial"
                if candidate_output.status
                is SequencePresentationStatus.PARTIAL
                else "",
            )
        )
        issues = list(dict.fromkeys(item for item in issues if item))
        if candidate_output.view_kind is SequenceOutputViewKind.TABLE:
            if not values:
                status = SequencePresentationStatus.EMPTY
                message = translate(
                    "CVMessages",
                    "Оба run не содержат typed values в selected input.",
                )
            elif issues:
                status = SequencePresentationStatus.PARTIAL
                message = (
                    translate(
                        "CVMessages",
                        "Показаны только однозначно сопоставленные typed values.",
                    )
                )
            else:
                status = SequencePresentationStatus.READY
                message = "Exact-input schema-compatible sample diff."
        elif not delta_series:
            status = SequencePresentationStatus.EMPTY
            message = translate("CVMessages", "Нет общих schema-valid plot samples для A/B delta.")
        elif issues:
            status = SequencePresentationStatus.PARTIAL
            message = (
                translate("CVMessages", "Plot delta содержит только exact matching sample keys.")
            )
        else:
            status = SequencePresentationStatus.READY
            message = "Exact-input schema-compatible per-sample plot delta."
        return _sample_comparison_result(
            baseline_ref,
            candidate_id,
            candidate_output,
            status=status,
            values=values,
            delta_series=delta_series,
            issue_codes=tuple(issues),
            message=message,
        )

    def build_manifest(
        self,
        context: SequenceContext,
        baseline_ref: SequenceBaselineRef,
        run_comparison: SequenceRunComparison,
        selection: SequenceSelection,
        sample_comparison: SequenceSampleComparison,
        *,
        dataset_slice_refs: tuple[str, ...] = (),
        metric_artifact_refs: tuple[str, ...] = (),
        qualification_record_ref: str = "",
    ) -> SequenceExperimentManifest:
        """Freeze one exact, schema-compatible exploratory A/B comparison."""

        if not baseline_ref.matches_context(context):
            raise ValueError(
                "Baseline belongs to another project/timeline revision."
            )
        if (
            run_comparison.baseline_ref != baseline_ref
            or run_comparison.candidate_run_id == baseline_ref.run_id
        ):
            raise ValueError("Run comparison identity does not match baseline.")
        if (
            run_comparison.status is not SequencePresentationStatus.READY
            or not run_comparison.input_compatible
            or run_comparison.issue_codes
            or run_comparison.classification != "exploratory"
        ):
            raise ValueError(
                "Only a ready exact-input exploratory comparison can be "
                "persisted."
            )
        rows = tuple(run_comparison.output_rows)
        if not rows or any(
            row.status is not SequencePresentationStatus.READY
            or not row.schema_compatible
            or row.baseline is None
            or row.candidate is None
            or row.issue_codes
            for row in rows
        ):
            raise ValueError(
                "Every persisted comparison channel must be complete and "
                "schema-compatible."
            )
        if (
            sample_comparison.baseline_ref != baseline_ref
            or sample_comparison.candidate_run_id
            != run_comparison.candidate_run_id
            or sample_comparison.status
            is not SequencePresentationStatus.READY
            or sample_comparison.issue_codes
            or sample_comparison.classification != "exploratory"
        ):
            raise ValueError(
                "The selected frame/pair/window comparison is not ready for "
                "persistence."
            )
        if (
            selection.context_digest != context.digest
            or selection.run_id != run_comparison.candidate_run_id
            or (
                selection.output_kind
                and selection.output_kind
                != sample_comparison.output_kind
            )
        ):
            raise ValueError(
                "Selected output identity does not match the comparison."
            )

        input_ref = selection.input_ref
        if isinstance(input_ref, SequenceTimelineSampleRef):
            if (input_ref.context_digest != context.digest
                    or input_ref.timeline_id != context.timeline_id
                    or input_ref.timeline_revision != context.timeline_revision):
                raise ValueError("Selected frame belongs to another context.")
            input_kind = "frame"
            start_frame = end_frame = anchor_frame = input_ref.timeline_frame_index
        elif isinstance(input_ref, SequenceFramePairRef):
            input_kind = "pair"
            start_frame = input_ref.reference.timeline_frame_index
            end_frame = input_ref.target.timeline_frame_index
            anchor_frame = input_ref.anchor.timeline_frame_index
        elif isinstance(input_ref, SequenceWindowRef):
            input_kind = "window"
            start_frame = input_ref.first.timeline_frame_index
            end_frame = input_ref.last.timeline_frame_index
            anchor_frame = input_ref.anchor.timeline_frame_index
        else:
            raise ValueError(
                "A durable Sequence experiment requires a typed frame, pair or "
                "bounded window selection."
            )
        if (
            sample_comparison.input_kind != ("sample" if input_kind == "frame" else input_kind)
            or sample_comparison.input_start_frame != start_frame
            or sample_comparison.input_end_frame != end_frame
            or sample_comparison.anchor_frame != anchor_frame
        ):
            raise ValueError(
                "Selected input bounds do not match the typed sample diff."
            )

        baseline = self._run_query.get_context_run_detail(
            context,
            baseline_ref.run_id,
        )
        candidate = self._run_query.get_context_run_detail(
            context,
            run_comparison.candidate_run_id,
        )
        for name, detail in (
            ("baseline", baseline),
            ("candidate", candidate),
        ):
            if detail.stale or detail.status != "completed":
                raise ValueError(
                    f"Durable experiment {name} must be completed and "
                    "non-stale."
                )
            if (
                detail.project_ref != context.project_ref
                or detail.timeline_id != context.timeline_id
                or detail.timeline_revision != context.timeline_revision
            ):
                raise ValueError(
                    f"Durable experiment {name} context identity changed."
                )
            if not detail.input_snapshot_hash:
                raise ValueError(
                    f"Durable experiment {name} has no frozen input hash."
                )
        if (
            baseline.input_snapshot_hash != baseline_ref.input_snapshot_hash
            or candidate.input_snapshot_hash
            != baseline_ref.input_snapshot_hash
        ):
            raise ValueError(
                "Experiment run input snapshot identity changed."
            )
        if (
            baseline.recipe_hash != run_comparison.baseline_recipe_hash
            or candidate.recipe_hash != run_comparison.candidate_recipe_hash
            or baseline.implementation_id
            != run_comparison.baseline_implementation_id
            or candidate.implementation_id
            != run_comparison.candidate_implementation_id
        ):
            raise ValueError(
                "Experiment run provenance changed after comparison."
            )

        baseline_schemas = self._schema_map(
            self._run_query.get_context_output_schemas(
                context,
                baseline.run_id,
            )
        )
        candidate_schemas = self._schema_map(
            self._run_query.get_context_output_schemas(
                context,
                candidate.run_id,
            )
        )
        row_kinds = tuple(row.output_kind for row in rows)
        if set(baseline_schemas) != set(candidate_schemas):
            raise ValueError(
                "Persisted output schema sets changed after comparison."
            )
        if set(row_kinds) != set(baseline_schemas):
            raise ValueError(
                "Comparison catalog does not cover every persisted output "
                "schema."
            )
        output_contracts: list[SequenceExperimentOutputContractRef] = []
        schema_digests: dict[str, str] = {}
        for output_kind in sorted(row_kinds):
            baseline_schema = baseline_schemas[output_kind]
            candidate_schema = candidate_schemas[output_kind]
            if baseline_schema != candidate_schema:
                raise ValueError(
                    f"Output schema {output_kind!r} changed after comparison."
                )
            row = next(
                item for item in rows if item.output_kind == output_kind
            )
            if (
                row.baseline_schema_version != baseline_schema.schema_version
                or row.candidate_schema_version
                != candidate_schema.schema_version
            ):
                raise ValueError(
                    f"Output schema version {output_kind!r} changed after "
                    "comparison."
                )
            schema_digest = hashlib.sha256(
                json.dumps(
                    baseline_schema.to_dict(),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            ).hexdigest()
            schema_digests[output_kind] = schema_digest
            output_contracts.append(
                SequenceExperimentOutputContractRef(
                    output_kind=output_kind,
                    schema_version=baseline_schema.schema_version,
                    schema_digest=schema_digest,
                    alignment=baseline_schema.alignment.value,
                    coordinate_space=baseline_schema.coordinate_space,
                    clock_domain=baseline_schema.clock_domain,
                    presentation_kinds=tuple(
                        item.value
                        for item in baseline_schema.presentation_kinds
                    ),
                )
            )

        selected_schema_digest = schema_digests.get(
            sample_comparison.output_kind
        )
        if not selected_schema_digest:
            raise ValueError(
                "Selected typed output has no exact persisted schema."
            )
        if input_kind == "frame" and baseline_schemas[sample_comparison.output_kind].alignment.value != "frame":
            raise ValueError("A frame experiment requires a persisted FRAME output schema.")
        selected_identities = tuple(
            self._run_query.validate_context_experiment_run(
                context, _manifest_run_ref(detail),
                selected_frame=anchor_frame if input_kind == "frame" else None,
                output_kind=sample_comparison.output_kind,
            )
            for detail in (baseline, candidate)
        )
        if input_kind == "frame" and (selected_identities[0] is None or selected_identities[0] != selected_identities[1]):
            raise ValueError("A/B frame observations do not refer to the same frozen input.")
        created_at = self._clock()
        if not isinstance(created_at, datetime):
            raise TypeError("Sequence experiment clock must return datetime.")
        if created_at.tzinfo is None or created_at.utcoffset() is None:
            raise ValueError(
                "Sequence experiment clock must return timezone-aware time."
            )
        qualification_ref = str(qualification_record_ref or "").strip()
        return SequenceExperimentManifest(
            project_ref=context.project_ref,
            project_revision=context.project_revision,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            created_at=created_at.isoformat(),
            baseline=_manifest_run_ref(baseline),
            candidate=_manifest_run_ref(candidate),
            selected_input=SequenceExperimentSelectionRef(
                input_kind=input_kind,
                start_frame=start_frame,
                end_frame=end_frame,
                anchor_frame=anchor_frame,
                output_kind=sample_comparison.output_kind,
                view_kind=sample_comparison.view_kind.value,
                output_schema_digest=selected_schema_digest,
            ),
            output_contracts=tuple(output_contracts),
            evaluation_protocol_ref=baseline_ref.evaluation_protocol_ref,
            dataset_slice_refs=dataset_slice_refs,
            metric_artifact_refs=metric_artifact_refs,
            qualification_record_ref=qualification_ref,
            qualification_status=(
                "external_record_linked"
                if qualification_ref
                else "not_evaluated"
            ),
        )

    @staticmethod
    def _schema_map(
        schemas: tuple[TemporalOutputSchema, ...],
    ) -> dict[str, TemporalOutputSchema]:
        by_kind: dict[str, TemporalOutputSchema] = {}
        for schema in schemas:
            if schema.output_kind in by_kind:
                raise ValueError(
                    "Duplicate persisted output schema for "
                    f"{schema.output_kind!r}."
                )
            by_kind[schema.output_kind] = schema
        return by_kind

    @staticmethod
    def _result(
        baseline_ref: SequenceBaselineRef,
        candidate: SequenceRunDetail,
        *,
        baseline: SequenceRunDetail,
        status: SequencePresentationStatus,
        input_compatible: bool,
        output_rows: tuple[SequenceOutputComparisonRow, ...] = (),
        issue_codes: tuple[str, ...] = (),
        message: str = "",
    ) -> SequenceRunComparison:
        return SequenceRunComparison(
            baseline_ref=baseline_ref,
            candidate_run_id=candidate.run_id,
            status=status,
            input_compatible=input_compatible,
            baseline_status=baseline.status,
            candidate_status=candidate.status,
            baseline_recipe_hash=baseline.recipe_hash,
            candidate_recipe_hash=candidate.recipe_hash,
            baseline_implementation_id=baseline.implementation_id,
            candidate_implementation_id=candidate.implementation_id,
            output_rows=output_rows,
            issue_codes=issue_codes,
            message=message,
        )

    @staticmethod
    def _unavailable(
        baseline_ref: SequenceBaselineRef,
        candidate_run_id: str,
        *,
        issue_code: str,
        message: str,
    ) -> SequenceRunComparison:
        return SequenceRunComparison(
            baseline_ref=baseline_ref,
            candidate_run_id=candidate_run_id,
            status=SequencePresentationStatus.UNAVAILABLE,
            input_compatible=False,
            baseline_status="",
            candidate_status="",
            baseline_recipe_hash="",
            candidate_recipe_hash="",
            baseline_implementation_id="",
            candidate_implementation_id="",
            issue_codes=(issue_code,),
            message=message,
        )

    @staticmethod
    def _failed(
        baseline_ref: SequenceBaselineRef,
        candidate_run_id: str,
        *,
        message: str,
    ) -> SequenceRunComparison:
        return SequenceRunComparison(
            baseline_ref=baseline_ref,
            candidate_run_id=candidate_run_id,
            status=SequencePresentationStatus.FAILED,
            input_compatible=False,
            baseline_status="",
            candidate_status="",
            baseline_recipe_hash="",
            candidate_recipe_hash="",
            baseline_implementation_id="",
            candidate_implementation_id="",
            issue_codes=("sequence_compare_metadata_failed",),
            message=message,
        )


def _sample_contract_issues(
    baseline: SequenceOutputPresentation,
    candidate: SequenceOutputPresentation,
) -> tuple[str, ...]:
    issues: list[str] = []
    if (
        baseline.output_kind != candidate.output_kind
        or baseline.schema_version != candidate.schema_version
        or baseline.alignment != candidate.alignment
        or baseline.view_kind is not candidate.view_kind
    ):
        issues.append("sequence_compare_sample_schema_mismatch")
    if baseline.coordinate_space != candidate.coordinate_space:
        issues.append(
            "sequence_compare_sample_coordinate_space_mismatch"
        )
    if baseline.clock_domain != candidate.clock_domain:
        issues.append("sequence_compare_sample_clock_domain_mismatch")
    if (
        baseline.input_kind != candidate.input_kind
        or baseline.input_start_frame != candidate.input_start_frame
        or baseline.input_end_frame != candidate.input_end_frame
        or baseline.anchor_frame != candidate.anchor_frame
    ):
        issues.append("sequence_compare_sample_input_alignment_mismatch")
    if len(baseline.columns) != len(candidate.columns):
        issues.append("sequence_compare_sample_schema_mismatch")
    else:
        for left, right in zip(
            baseline.columns,
            candidate.columns,
            strict=True,
        ):
            if left.unit != right.unit:
                issues.append("sequence_compare_sample_units_mismatch")
            if (
                left.path != right.path
                or left.label != right.label
                or left.value_kind != right.value_kind
            ):
                issues.append("sequence_compare_sample_schema_mismatch")
    return tuple(dict.fromkeys(issues))


def _sample_values(
    baseline: SequenceOutputPresentation,
    candidate: SequenceOutputPresentation,
) -> tuple[
    tuple[SequenceSampleComparisonValue, ...],
    tuple[str, ...],
    bool,
]:
    baseline_rows = tuple(baseline.rows)
    candidate_rows = tuple(candidate.rows)
    if len(baseline_rows) > 1 or len(candidate_rows) > 1:
        return (
            (),
            ("sequence_compare_sample_rows_ambiguous",),
            True,
        )
    if not baseline_rows and not candidate_rows:
        return (), (), False
    issues: list[str] = []
    if not baseline_rows:
        issues.append("sequence_compare_sample_missing_from_baseline")
    if not candidate_rows:
        issues.append("sequence_compare_sample_missing_from_candidate")
    if baseline_rows and candidate_rows:
        baseline_row = baseline_rows[0]
        candidate_row = candidate_rows[0]
        if (
            baseline_row.timeline_frame_index
            != candidate_row.timeline_frame_index
            or baseline_row.sequence_number
            != candidate_row.sequence_number
        ):
            return (
                (),
                ("sequence_compare_sample_key_mismatch",),
                True,
            )
    width = len(candidate.columns)
    baseline_values = (
        baseline_rows[0].values
        if baseline_rows
        else (None,) * width
    )
    candidate_values = (
        candidate_rows[0].values
        if candidate_rows
        else (None,) * width
    )
    return (
        tuple(
            SequenceSampleComparisonValue(
                column=column,
                baseline_value=baseline_value,
                candidate_value=candidate_value,
            )
            for column, baseline_value, candidate_value in zip(
                candidate.columns,
                baseline_values,
                candidate_values,
                strict=True,
            )
        ),
        tuple(issues),
        False,
    )


def _sample_delta_series(
    baseline: SequenceOutputPresentation,
    candidate: SequenceOutputPresentation,
) -> tuple[tuple[SequencePlotSeries, ...], tuple[str, ...], bool]:
    baseline_by_path = {
        item.path: item for item in baseline.series
    }
    candidate_by_path = {
        item.path: item for item in candidate.series
    }
    if set(baseline_by_path) != set(candidate_by_path):
        return (
            (),
            ("sequence_compare_sample_plot_schema_mismatch",),
            True,
        )
    issues: list[str] = []
    result: list[SequencePlotSeries] = []
    for path in sorted(candidate_by_path):
        baseline_series = baseline_by_path[path]
        candidate_series = candidate_by_path[path]
        if (
            baseline_series.unit != candidate_series.unit
            or baseline_series.label != candidate_series.label
        ):
            return (
                (),
                ("sequence_compare_sample_plot_schema_mismatch",),
                True,
            )
        baseline_points = _point_map(baseline_series)
        candidate_points = _point_map(candidate_series)
        if baseline_points is None or candidate_points is None:
            return (
                (),
                ("sequence_compare_sample_plot_keys_ambiguous",),
                True,
            )
        shared_keys = sorted(set(baseline_points) & set(candidate_points))
        if set(baseline_points) != set(candidate_points):
            issues.append("sequence_compare_sample_plot_points_missing")
        points = []
        for key in shared_keys:
            baseline_point = baseline_points[key]
            candidate_point = candidate_points[key]
            delta = candidate_point.value - baseline_point.value
            if not math.isfinite(delta):
                return (
                    (),
                    ("sequence_compare_sample_plot_delta_invalid",),
                    True,
                )
            points.append(
                SequencePlotPoint(
                    timeline_frame_index=key[0],
                    sequence_number=key[1],
                    value=delta,
                    selected=(
                        baseline_point.selected
                        or candidate_point.selected
                    ),
                )
            )
        if points:
            result.append(
                SequencePlotSeries(
                    path=f"delta.{path}",
                    label=f"Δ {candidate_series.label}",
                    unit=candidate_series.unit,
                    points=tuple(points),
                )
            )
    return tuple(result), tuple(dict.fromkeys(issues)), False


def _point_map(
    series: SequencePlotSeries,
) -> dict[tuple[int, int], SequencePlotPoint] | None:
    result: dict[tuple[int, int], SequencePlotPoint] = {}
    for point in series.points:
        key = (
            point.timeline_frame_index,
            point.sequence_number,
        )
        if key in result:
            return None
        result[key] = point
    return result


def _sample_comparison_result(
    baseline_ref: SequenceBaselineRef,
    candidate_run_id: str,
    candidate: SequenceOutputPresentation,
    *,
    status: SequencePresentationStatus,
    values: tuple[SequenceSampleComparisonValue, ...] = (),
    delta_series: tuple[SequencePlotSeries, ...] = (),
    issue_codes: tuple[str, ...] = (),
    message: str = "",
) -> SequenceSampleComparison:
    return SequenceSampleComparison(
        baseline_ref=baseline_ref,
        candidate_run_id=candidate_run_id,
        status=status,
        output_kind=candidate.output_kind,
        view_kind=candidate.view_kind,
        input_kind=candidate.input_kind,
        input_start_frame=candidate.input_start_frame,
        input_end_frame=candidate.input_end_frame,
        anchor_frame=candidate.anchor_frame,
        values=values,
        delta_series=delta_series,
        issue_codes=issue_codes,
        message=message,
    )


def _manifest_run_ref(detail: SequenceRunDetail) -> SequenceExperimentRunRef:
    return SequenceExperimentRunRef(
        run_id=detail.run_id,
        processor_id=detail.processor_id,
        input_snapshot_hash=detail.input_snapshot_hash,
        config_hash=detail.config_hash,
        recipe_hash=detail.recipe_hash,
        implementation_id=detail.implementation_id,
        runtime_id=detail.runtime_id,
        authored_recipe_digest=detail.authored_recipe_digest,
        compiled_plan_digest=detail.compiled_plan_digest,
        status=detail.status,
    )


__all__ = ["SequenceExperimentAdapter", "SequenceExperimentQueryLike"]
