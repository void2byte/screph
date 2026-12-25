"""Bounded metadata query over the existing temporal run store."""

from __future__ import annotations

import inspect
import json
import math
from contextlib import contextmanager
from typing import Any, Mapping, Protocol

from screen_selector.cv.result_store.temporal_store import (
    TemporalEntityInventoryPage,
    TemporalIssueInventoryPage,
    TemporalOutputChannelPage,
    TemporalRunIndexUnavailableError,
    TemporalRunStoreError,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)

from ..contracts import (
    SequenceContext,
    SequenceEntityPage,
    SequenceEntityRow,
    SequenceIssuePage,
    SequenceIssueRow,
    SequenceFramePairRef,
    SequenceObservationProjection,
    SequenceOutputChannelPage,
    SequenceOutputChannelRow,
    SequencePresentationStatus,
    SequenceResultPresentation,
    SequenceResultInventory,
    SequenceRunDetail,
    SequenceRunRow,
    SequenceSampleProjection,
    SequenceSelection,
    SequenceTimelinePoint,
    SequenceTimelineSampleRef,
    SequenceTrackRow,
    SequenceTrackStateSpan,
    SequenceWindowRef,
)
from .output_presentation import (
    build_sequence_output_presentation,
    sequence_output_contract_mismatches,
)
from .scalar_evidence import project_scalar_evidence
from screph_process.messages import translate


_MAX_OBSERVATION_WINDOW_FRAMES = 200


class TemporalRunQueryLike(Protocol):
    def list_runs(self) -> tuple[object, ...]: ...

    def get_run_input_snapshot(self, run_id: str) -> Mapping[str, Any]: ...

    def get_run(self, run_id: str) -> object: ...

    def get_run_config(self, run_id: str) -> Mapping[str, Any]: ...

    def get_run_provenance(self, run_id: str) -> Mapping[str, Any]: ...

    def query_track_inventory(self, run_id: str) -> tuple[object, ...]: ...

    def query_output_channel_page(
        self,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> TemporalOutputChannelPage: ...

    def query_entity_inventory_page(
        self,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> TemporalEntityInventoryPage: ...

    def query_issue_inventory_page(
        self,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
        severity: str = "",
    ) -> TemporalIssueInventoryPage: ...

    def project_to_timeline(
        self,
        run_id: str,
        *,
        timeline_id: str,
        timeline_revision: int,
        start_frame: int,
        end_frame: int,
        max_points: int | None = None,
        require_indexed: bool = False,
    ) -> tuple[object, ...]: ...

    def query_track_mask_preview(
        self,
        run_id: str,
        track_id: str,
        *,
        max_preview_bytes: int,
        max_preview_dimension: int,
    ) -> object: ...


class SequenceResultQueryAdapter:
    """Filters run metadata by exact timeline identity and revision.

    Interactive projections explicitly require the store's indexed path and
    never opt into its legacy full-scan fallback. Project refs are required by
    default; the explicit compatibility flag is the only way to expose legacy
    unbound metadata.
    """

    def __init__(
        self,
        query_service: TemporalRunQueryLike,
        *,
        allow_unbound_legacy: bool = False,
        require_output_schema_presentation: bool = False,
    ) -> None:
        self._query_service = query_service
        self._allow_unbound_legacy = bool(allow_unbound_legacy)
        self._require_output_schema_presentation = bool(
            require_output_schema_presentation
        )

    def list_context_runs(
        self,
        context: SequenceContext,
    ) -> tuple[tuple[SequenceRunRow, ...], tuple[str, ...]]:
        if not context.timeline_id:
            return (), ()
        rows = []
        messages = []
        hidden_unbound_count = 0
        try:
            records = self._query_service.list_runs()
        except Exception as exc:
            return (), (translate(
                "CVMessages",
                "Список temporal runs недоступен ({exc}).",
            ).format(exc=exc),)
        for record in records:
            run_id = str(getattr(record, "run_id", "") or "")
            try:
                snapshot = self._query_service.get_run_input_snapshot(run_id)
            except Exception as exc:
                messages.append(translate(
                    "CVMessages",
                    "Run {run_id}: метаданные недоступны ({exc}).",
                ).format(run_id=run_id, exc=exc))
                continue
            if str(snapshot.get("timeline_id") or "") != context.timeline_id:
                continue
            try:
                stored_revision = int(snapshot.get("timeline_revision", -1))
            except (TypeError, ValueError):
                stored_revision = -1
            if stored_revision != context.timeline_revision:
                continue
            stored_project_ref = str(snapshot.get("project_ref") or "")
            if not stored_project_ref and not self._allow_unbound_legacy:
                hidden_unbound_count += 1
                continue
            if stored_project_ref and stored_project_ref != context.project_ref:
                continue

            coverage = getattr(record, "coverage", None)
            status = getattr(record, "status", "")
            status_text = str(getattr(status, "value", status))
            rows.append(
                SequenceRunRow(
                    run_id=run_id,
                    processor_id=str(getattr(record, "processor_id", "") or ""),
                    status=status_text,
                    requested_count=int(
                        getattr(coverage, "requested_count", 0) or 0
                    ),
                    visited_count=int(getattr(coverage, "visited_count", 0) or 0),
                    issue_count=len(tuple(getattr(record, "issues", ()) or ())),
                    stale=bool(getattr(record, "stale", False)),
                    stale_reason=str(getattr(record, "stale_reason", "") or ""),
                )
            )
        if hidden_unbound_count:
            messages.append(
                translate(
                    "CVMessages",
                    "Скрыто legacy runs без project binding: {hidden_unbound_count}.",
                ).format(hidden_unbound_count=hidden_unbound_count)
            )
        ordered = tuple(sorted(rows, key=lambda item: item.run_id, reverse=True))
        return ordered, tuple(messages)

    def get_context_run_detail(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceRunDetail:
        snapshot = self._query_service.get_run_input_snapshot(run_id)
        self._require_context_snapshot(context, run_id, snapshot)
        record = self._query_service.get_run(run_id)
        config = self._query_service.get_run_config(run_id)
        provenance = self._query_service.get_run_provenance(run_id)
        recipe = config.get("execution_recipe")
        recipe_mapping = recipe if isinstance(recipe, Mapping) else {}
        capability = config.get("capability_plan")
        capability_mapping = (
            capability if isinstance(capability, Mapping) else {}
        )
        return SequenceRunDetail(
            run_id=run_id,
            processor_id=str(getattr(record, "processor_id", "") or ""),
            project_ref=str(snapshot.get("project_ref") or ""),
            timeline_id=str(snapshot.get("timeline_id") or ""),
            timeline_revision=int(snapshot.get("timeline_revision") or 0),
            input_snapshot_hash=str(
                getattr(record, "input_snapshot_hash", "") or ""
            ),
            config_hash=str(getattr(record, "config_hash", "") or ""),
            recipe_hash=str(
                config.get("execution_recipe_hash")
                or recipe_mapping.get("recipe_hash")
                or ""
            ),
            execution_scope=str(config.get("scope") or ""),
            parameter_revision=int(config.get("parameter_revision") or 0),
            implementation_id=str(provenance.get("implementation_id") or ""),
            runtime_id=str(provenance.get("runtime_id") or ""),
            authored_recipe_digest=str(
                config.get("authored_recipe_digest") or ""
            ),
            compiled_plan_digest=str(
                config.get("compiled_plan_digest") or ""
            ),
            capability_ready=(
                bool(capability_mapping.get("ready"))
                if "ready" in capability_mapping
                else None
            ),
            status=str(
                getattr(
                    getattr(record, "status", ""),
                    "value",
                    getattr(record, "status", ""),
                )
                or ""
            ),
            stale=bool(getattr(record, "stale", False)),
        )

    def build_context_runtime_evidence_ref(
        self,
        context: SequenceContext,
        run_id: str,
    ):
        """Bind Runtime handoff to this exact project/timeline run."""

        snapshot = self._query_service.get_run_input_snapshot(run_id)
        self._require_context_snapshot(context, run_id, snapshot)
        builder = getattr(
            self._query_service,
            "build_runtime_evidence_ref",
            None,
        )
        if not callable(builder):
            raise RuntimeError(
                "Temporal run query owner does not publish Runtime evidence refs"
            )
        return builder(run_id)

    def get_context_output_schemas(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> tuple[TemporalOutputSchema, ...]:
        """Return exact persisted schemas after project/timeline validation."""

        self._require_context_snapshot(
            context,
            run_id,
            self._query_service.get_run_input_snapshot(run_id),
        )
        return self._output_schemas(run_id)

    def validate_context_experiment_run(self, context, run_ref, *, selected_frame=None, output_kind=""):
        """Re-read exact immutable dependencies through the current scoped query."""
        from .experiment_validation import validate_experiment_run

        return validate_experiment_run(
            self._query_service, context, run_ref,
            selected_frame=selected_frame, output_kind=output_kind,
        )

    @contextmanager
    def immutable_experiment_operation(self, authority):
        reader = self._query_service.immutable_experiment_reader(authority)
        with reader.operation() as operation:
            yield SequenceResultQueryAdapter(operation, require_output_schema_presentation=True)

    def prepare_immutable_experiment_file_read(self, authority):
        return self._query_service.immutable_experiment_reader(authority).prepare_file_read()

    def get_context_run_parameters(self, context, run_id):
        snapshot = self._query_service.get_run_input_snapshot(run_id)
        self._require_context_snapshot(context, run_id, snapshot)
        return dict(self._query_service.get_run_config(run_id)["params"])

    def experiment_origin_context(self, manifest):
        from .experiment_validation import experiment_origin_context

        snapshot = self._query_service.get_run_input_snapshot(manifest.candidate.run_id)
        frames = [entry["timeline_placement"]["timeline_frame_index"]
            for entry in snapshot["entries"] if entry["timeline_placement"] is not None]
        return experiment_origin_context(manifest, source_frame_count=max(frames, default=-1) + 1)

    def get_context_track_inventory(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> tuple[SequenceTrackRow, ...]:
        snapshot = self._query_service.get_run_input_snapshot(run_id)
        self._require_context_snapshot(context, run_id, snapshot)
        records = self._query_service.query_track_inventory(run_id)
        timeline_by_sequence = _timeline_by_sequence(snapshot, run_id)

        rows: list[SequenceTrackRow] = []
        for item in records:
            spans = []
            for state_span in tuple(getattr(item, "state_spans", ()) or ()):
                first_sequence = int(
                    getattr(state_span, "first_sequence", -1)
                )
                last_sequence = int(
                    getattr(state_span, "last_sequence", -1)
                )
                if (
                    first_sequence not in timeline_by_sequence
                    or last_sequence not in timeline_by_sequence
                ):
                    raise TemporalRunStoreError(
                        "Track lifecycle cannot be projected from the frozen "
                        f"input snapshot for run {run_id!r}."
                    )
                first_frame = timeline_by_sequence[first_sequence]
                last_frame = timeline_by_sequence[last_sequence]
                spans.append(
                    SequenceTrackStateSpan(
                        state=str(getattr(state_span, "state", "") or ""),
                        first_sequence=first_sequence,
                        last_sequence=last_sequence,
                        start_frame=min(first_frame, last_frame),
                        end_frame=max(first_frame, last_frame),
                        observation_count=int(
                            getattr(state_span, "observation_count", 0)
                        ),
                    )
                )
            rows.append(
                SequenceTrackRow(
                    track_id=str(getattr(item, "track_id", "") or ""),
                    output_kind=str(
                        getattr(item, "output_kind", "") or ""
                    ),
                    first_sequence=int(
                        getattr(item, "first_sequence", 0)
                    ),
                    last_sequence=int(getattr(item, "last_sequence", 0)),
                    observation_count=int(
                        getattr(item, "observation_count", 0)
                    ),
                    tracked_count=int(getattr(item, "tracked_count", 0)),
                    lost_count=int(getattr(item, "lost_count", 0)),
                    empty_count=int(getattr(item, "empty_count", 0)),
                    keyframe_count=int(
                        getattr(item, "keyframe_count", 0)
                    ),
                    confidence_count=int(
                        getattr(item, "confidence_count", 0)
                    ),
                    last_state=str(
                        getattr(item, "last_state", "") or ""
                    ),
                    mean_confidence=(
                        float(getattr(item, "mean_confidence"))
                        if getattr(item, "mean_confidence", None) is not None
                        else None
                    ),
                    minimum_confidence=(
                        float(getattr(item, "minimum_confidence"))
                        if getattr(item, "minimum_confidence", None) is not None
                        else None
                    ),
                    maximum_confidence=(
                        float(getattr(item, "maximum_confidence"))
                        if getattr(item, "maximum_confidence", None) is not None
                        else None
                    ),
                    state_spans=tuple(spans),
                    lifecycle_truncated=bool(
                        getattr(item, "lifecycle_truncated", False)
                    ),
                )
            )
        return tuple(rows)

    def get_context_track_mask_preview(
        self,
        context: SequenceContext,
        run_id: str,
        track_id: str,
        *,
        max_preview_bytes: int = 256 * 1024,
        max_preview_dimension: int = 256,
    ):
        self._require_context_snapshot(
            context,
            run_id,
            self._query_service.get_run_input_snapshot(run_id),
        )
        getter = getattr(
            self._query_service,
            "query_track_mask_preview",
            None,
        )
        if not callable(getter):
            raise TemporalRunStoreError(
                "Temporal mask preview query is unavailable."
            )
        return getter(
            run_id,
            track_id,
            max_preview_bytes=max_preview_bytes,
            max_preview_dimension=max_preview_dimension,
        )

    def get_context_output_channel_page(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> SequenceOutputChannelPage:
        self._require_context_snapshot(
            context,
            run_id,
            self._query_service.get_run_input_snapshot(run_id),
        )
        getter = getattr(
            self._query_service,
            "query_output_channel_page",
            None,
        )
        if not callable(getter):
            return SequenceOutputChannelPage((), "", 0)
        page = getter(
            run_id,
            cursor=cursor,
            limit=limit,
        )
        return SequenceOutputChannelPage(
            items=tuple(
                SequenceOutputChannelRow(
                    output_kind=str(
                        getattr(item, "output_kind", "") or ""
                    ),
                    first_sequence=int(
                        getattr(item, "first_sequence", 0)
                    ),
                    last_sequence=int(getattr(item, "last_sequence", 0)),
                    observation_count=int(
                        getattr(item, "observation_count", 0)
                    ),
                    empty_count=int(getattr(item, "empty_count", 0)),
                    entity_count=int(getattr(item, "entity_count", 0)),
                    confidence_count=int(
                        getattr(item, "confidence_count", 0)
                    ),
                    mean_confidence=_finite_float(
                        getattr(item, "mean_confidence", None)
                    ),
                    minimum_confidence=_finite_float(
                        getattr(item, "minimum_confidence", None)
                    ),
                    maximum_confidence=_finite_float(
                        getattr(item, "maximum_confidence", None)
                    ),
                )
                for item in tuple(getattr(page, "items", ()) or ())
            ),
            next_cursor=str(getattr(page, "next_cursor", "") or ""),
            total_count=int(getattr(page, "total_count", 0)),
        )

    def get_context_entity_page(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
    ) -> SequenceEntityPage:
        snapshot = self._query_service.get_run_input_snapshot(run_id)
        self._require_context_snapshot(
            context,
            run_id,
            snapshot,
        )
        getter = getattr(
            self._query_service,
            "query_entity_inventory_page",
            None,
        )
        if not callable(getter):
            return SequenceEntityPage((), "", 0)
        page = getter(run_id, cursor=cursor, limit=limit)
        timeline_by_sequence = _timeline_by_sequence(snapshot, run_id)
        event_schemas = tuple(
            schema
            for schema in self._output_schemas(run_id)
            if schema.output_kind == "temporal_event"
            and schema.event is not None
        )
        rows = []
        for item in tuple(getattr(page, "items", ()) or ()):
            output_kind = str(
                getattr(item, "output_kind", "") or ""
            )
            first_sequence = int(
                getattr(item, "first_sequence", 0)
            )
            last_sequence = int(getattr(item, "last_sequence", 0))
            entity_type = str(
                getattr(item, "entity_type", "") or ""
            ).strip()
            start_frame = None
            end_frame = None
            if output_kind == "temporal_event":
                if len(event_schemas) != 1 or not entity_type:
                    raise TemporalRunStoreError(
                        "Typed event inventory requires one persisted event "
                        f"schema and event_type for run {run_id!r}."
                    )
                if (
                    first_sequence not in timeline_by_sequence
                    or last_sequence not in timeline_by_sequence
                ):
                    raise TemporalRunStoreError(
                        "Event inventory cannot be projected from the frozen "
                        f"input snapshot for run {run_id!r}."
                    )
                first_frame = timeline_by_sequence[first_sequence]
                last_frame = timeline_by_sequence[last_sequence]
                start_frame = min(first_frame, last_frame)
                end_frame = max(first_frame, last_frame)
            rows.append(
                SequenceEntityRow(
                    entity_id=str(
                        getattr(item, "entity_id", "") or ""
                    ),
                    entity_type=entity_type,
                    output_kind=output_kind,
                    first_sequence=first_sequence,
                    last_sequence=last_sequence,
                    start_frame=start_frame,
                    end_frame=end_frame,
                    observation_count=int(
                        getattr(item, "observation_count", 0)
                    ),
                    tracked_count=int(
                        getattr(item, "tracked_count", 0)
                    ),
                    lost_count=int(getattr(item, "lost_count", 0)),
                    empty_count=int(getattr(item, "empty_count", 0)),
                    keyframe_count=int(
                        getattr(item, "keyframe_count", 0)
                    ),
                    last_state=str(
                        getattr(item, "last_state", "") or ""
                    ),
                    confidence_count=int(
                        getattr(item, "confidence_count", 0)
                    ),
                    mean_confidence=_finite_float(
                        getattr(item, "mean_confidence", None)
                    ),
                    minimum_confidence=_finite_float(
                        getattr(item, "minimum_confidence", None)
                    ),
                    maximum_confidence=_finite_float(
                        getattr(item, "maximum_confidence", None)
                    ),
                    lifecycle_truncated=bool(
                        getattr(item, "lifecycle_truncated", False)
                    ),
                )
            )
        return SequenceEntityPage(
            items=tuple(rows),
            next_cursor=str(getattr(page, "next_cursor", "") or ""),
            total_count=int(getattr(page, "total_count", 0)),
        )

    def get_context_issue_page(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        cursor: str = "",
        limit: int = 100,
        severity: str = "",
    ) -> SequenceIssuePage:
        self._require_context_snapshot(
            context,
            run_id,
            self._query_service.get_run_input_snapshot(run_id),
        )
        getter = getattr(
            self._query_service,
            "query_issue_inventory_page",
            None,
        )
        if not callable(getter):
            return SequenceIssuePage((), "", 0)
        try:
            signature = inspect.signature(getter)
        except (TypeError, ValueError):
            signature = None
        supports_severity = bool(
            signature is not None
            and (
                "severity" in signature.parameters
                or any(
                    parameter.kind is inspect.Parameter.VAR_KEYWORD
                    for parameter in signature.parameters.values()
                )
            )
        )
        if supports_severity:
            page = getter(
                run_id,
                cursor=cursor,
                limit=limit,
                severity=severity,
            )
        else:
            # Keep adapters compatible with pre-filter query services. A
            # legacy service can only be used for the unfiltered view; a
            # requested severity must fail closed rather than widen results.
            if severity:
                raise TypeError(
                    "The query service does not support severity filtering."
                )
            page = getter(
                run_id,
                cursor=cursor,
                limit=limit,
            )
        return SequenceIssuePage(
            items=tuple(
                SequenceIssueRow(
                    code=str(getattr(item, "code", "") or ""),
                    severity=str(
                        getattr(item, "severity", "unknown") or "unknown"
                    ),
                    occurrence_count=int(
                        getattr(item, "occurrence_count", 0)
                    ),
                    first_sequence=(
                        int(getattr(item, "first_sequence"))
                        if getattr(item, "first_sequence", None) is not None
                        else None
                    ),
                    last_sequence=(
                        int(getattr(item, "last_sequence"))
                        if getattr(item, "last_sequence", None) is not None
                        else None
                    ),
                    unscoped_count=int(
                        getattr(item, "unscoped_count", 0)
                    ),
                    message_preview=str(
                        getattr(item, "message_preview", "") or ""
                    ),
                    message_truncated=bool(
                        getattr(item, "message_truncated", False)
                    ),
                    evidence_ref=str(
                        getattr(item, "evidence_ref", "") or ""
                    ),
                )
                for item in tuple(getattr(page, "items", ()) or ())
            ),
            next_cursor=str(getattr(page, "next_cursor", "") or ""),
            total_count=int(getattr(page, "total_count", 0)),
        )

    def get_context_result_inventory(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        output_cursor: str = "",
        entity_cursor: str = "",
        issue_cursor: str = "",
        limit: int = 100,
        issue_severity: str = "",
    ) -> SequenceResultInventory:
        outputs = self.get_context_output_channel_page(
            context,
            run_id,
            cursor=output_cursor,
            limit=limit,
        )
        entities = self.get_context_entity_page(
            context,
            run_id,
            cursor=entity_cursor,
            limit=limit,
        )
        issues = self.get_context_issue_page(
            context,
            run_id,
            cursor=issue_cursor,
            limit=limit,
            severity=issue_severity,
        )
        return SequenceResultInventory(
            run_id=run_id,
            output_channels=outputs.items,
            entities=entities.items,
            issues=issues.items,
            output_next_cursor=outputs.next_cursor,
            entity_next_cursor=entities.next_cursor,
            issue_next_cursor=issues.next_cursor,
            output_total_count=outputs.total_count,
            entity_total_count=entities.total_count,
            issue_total_count=issues.total_count,
            issue_severity=str(issue_severity or "").strip().lower(),
        )

    def query_context_observation_window(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        start_frame: int,
        end_frame: int,
        output_kind: str = "",
    ) -> tuple[SequenceSampleProjection, ...]:
        """Read one exact typed observation window through the indexed store.

        This seam is intentionally stricter than the presentation query: it
        never downsamples and never falls back to a full-run scan.
        """

        normalized_run_id = str(run_id or "").strip()
        if not normalized_run_id:
            raise ValueError("run_id must not be empty.")
        if not isinstance(context, SequenceContext):
            raise TypeError("context must be a SequenceContext.")
        scope = context.scope
        if scope is None or not context.source_ready:
            raise LookupError("Sequence source scope is not ready.")
        try:
            window_start = int(start_frame)
            window_end = int(end_frame)
        except (TypeError, ValueError, OverflowError) as exc:
            raise TypeError(
                "Observation window bounds must be integers."
            ) from exc
        if window_start < scope.start_frame or window_end > scope.end_frame:
            raise LookupError(
                "Observation window is outside the active Sequence scope."
            )
        if window_end < window_start:
            raise ValueError(
                "Observation window end must not precede its start."
            )
        frame_count = window_end - window_start + 1
        if frame_count > _MAX_OBSERVATION_WINDOW_FRAMES:
            raise ValueError(
                "Observation window exceeds the 200-frame bounded-read "
                "contract."
            )
        projector = getattr(self._query_service, "project_to_timeline", None)
        if not callable(projector):
            raise LookupError(
                "Temporal query service has no bounded Timeline projection."
            )

        snapshot = self._query_service.get_run_input_snapshot(
            normalized_run_id
        )
        self._require_context_snapshot(
            context,
            normalized_run_id,
            snapshot,
        )
        record = self._query_service.get_run(normalized_run_id)
        if bool(getattr(record, "stale", False)):
            raise LookupError("Observation window run is stale.")
        output_schemas = self._output_schemas(normalized_run_id)
        output_schemas_by_kind = {
            item.output_kind: item
            for item in output_schemas
        }
        if len(output_schemas_by_kind) != len(output_schemas):
            raise LookupError(
                "Bounded observation window has ambiguous output schemas."
            )
        requested_output_kind = str(output_kind or "").strip()
        if (
            requested_output_kind
            and requested_output_kind not in output_schemas_by_kind
        ):
            raise LookupError(
                "Bounded observation window has no persisted schema for "
                f"{requested_output_kind!r}."
            )
        try:
            raw_samples = tuple(
                projector(
                    normalized_run_id,
                    timeline_id=context.timeline_id,
                    timeline_revision=context.timeline_revision,
                    start_frame=window_start,
                    end_frame=window_end,
                    max_points=None,
                    require_indexed=True,
                )
            )
        except TemporalRunIndexUnavailableError as exc:
            raise LookupError(
                f"Indexed observation window is unavailable ({exc})."
            ) from exc
        samples = tuple(
            _sample_projection(
                normalized_run_id,
                item,
                output_schemas=output_schemas_by_kind,
                selected_output_kind=requested_output_kind,
            )
            for item in raw_samples
        )
        identities: set[tuple[int, int]] = set()
        for sample in samples:
            if not (
                window_start
                <= sample.timeline_frame_index
                <= window_end
            ):
                raise LookupError(
                    "Bounded query returned a sample outside its window."
                )
            identity = (
                sample.timeline_frame_index,
                sample.sequence_number,
            )
            if identity in identities:
                raise LookupError(
                    "Bounded query returned duplicate sample identity."
                )
            identities.add(identity)
        return tuple(
            sorted(
                samples,
                key=lambda item: (
                    item.timeline_frame_index,
                    item.sequence_number,
                ),
            )
        )

    def query_context_presentation(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        max_points: int = 200,
        viewport: tuple[int, int] | None = None,
        selection: SequenceSelection | None = None,
    ) -> SequenceResultPresentation:
        """Build one bounded playhead + viewport projection for presentation UI."""

        scope = context.scope
        viewport_start = scope.start_frame if scope is not None else 0
        viewport_end = scope.end_frame if scope is not None else 0
        anchor_frame = scope.anchor_frame if scope is not None else 0
        if not run_id:
            return SequenceResultPresentation(
                context_digest=context.digest,
                run_id="",
                status=SequencePresentationStatus.IDLE,
                viewport_start=viewport_start,
                viewport_end=viewport_end,
                anchor_frame=anchor_frame,
                message=translate("CVMessages", "Выберите run для bounded-проекции результата."),
            )
        if scope is None or not context.source_ready:
            return SequenceResultPresentation(
                context_digest=context.digest,
                run_id=run_id,
                status=SequencePresentationStatus.IDLE,
                viewport_start=viewport_start,
                viewport_end=viewport_end,
                anchor_frame=anchor_frame,
                message=translate("CVMessages", "Источник последовательности пока не готов."),
            )

        selection_issue = _selection_contract_issue(
            selection,
            context=context,
            run_id=run_id,
        )
        if selection_issue:
            return SequenceResultPresentation(
                context_digest=context.digest,
                run_id=run_id,
                status=SequencePresentationStatus.UNAVAILABLE,
                viewport_start=scope.start_frame,
                viewport_end=scope.end_frame,
                anchor_frame=scope.anchor_frame,
                message=selection_issue,
            )
        if selection is not None and selection.timeline_frame_index >= 0:
            anchor_frame = selection.timeline_frame_index

        budget = max(1, min(int(max_points), 1000))
        if viewport is None:
            viewport_start, viewport_end = _bounded_viewport(
                scope.start_frame,
                scope.end_frame,
                anchor_frame,
                budget,
            )
        else:
            requested_start, requested_end = (
                int(viewport[0]),
                int(viewport[1]),
            )
            viewport_start = max(scope.start_frame, requested_start)
            viewport_end = min(scope.end_frame, requested_end)
            if viewport_end < viewport_start:
                return SequenceResultPresentation(
                    context_digest=context.digest,
                    run_id=run_id,
                    status=SequencePresentationStatus.UNAVAILABLE,
                    viewport_start=scope.start_frame,
                    viewport_end=scope.end_frame,
                    anchor_frame=anchor_frame,
                    message=translate("CVMessages", "Timeline viewport выходит за пределы scope."),
                )
            if viewport_end - viewport_start + 1 > budget:
                viewport_start, viewport_end = _bounded_viewport(
                    viewport_start,
                    viewport_end,
                    (viewport_start + viewport_end) // 2,
                    budget,
                )
        projector = getattr(self._query_service, "project_to_timeline", None)
        if not callable(projector):
            return SequenceResultPresentation(
                context_digest=context.digest,
                run_id=run_id,
                status=SequencePresentationStatus.UNAVAILABLE,
                viewport_start=viewport_start,
                viewport_end=viewport_end,
                anchor_frame=anchor_frame,
                message=(
                    translate(
                        "CVMessages",
                        "Temporal query service не публикует bounded Timeline projection.",
                    )
                ),
            )

        try:
            snapshot = self._query_service.get_run_input_snapshot(run_id)
            self._require_context_snapshot(context, run_id, snapshot)
            record = self._query_service.get_run(run_id)
            raw_status = getattr(record, "status", "")
            run_status = str(getattr(raw_status, "value", raw_status) or "")
            if bool(getattr(record, "stale", False)):
                stale_reason = str(
                    getattr(record, "stale_reason", "") or ""
                ).strip()
                return SequenceResultPresentation(
                    context_digest=context.digest,
                    run_id=run_id,
                    status=SequencePresentationStatus.STALE,
                    viewport_start=viewport_start,
                    viewport_end=viewport_end,
                    anchor_frame=anchor_frame,
                    message=(
                        translate("CVMessages", "Run помечен stale")
                        + (f": {stale_reason}" if stale_reason else ".")
                    ),
                    run_status=run_status,
                    viewport_clipped=(
                        viewport_start > scope.start_frame
                        or viewport_end < scope.end_frame
                    ),
                )
            config_getter = getattr(
                self._query_service,
                "get_run_config",
                None,
            )
            config = (
                config_getter(run_id)
                if callable(config_getter)
                else {}
            )
            config_mapping = config if isinstance(config, Mapping) else {}
            provenance_getter = getattr(
                self._query_service,
                "get_run_provenance",
                None,
            )
            provenance = (
                provenance_getter(run_id)
                if callable(provenance_getter)
                else {}
            )
            provenance_mapping = (
                provenance if isinstance(provenance, Mapping) else {}
            )
            recipe_mapping = config_mapping.get("execution_recipe")
            recipe_mapping = (
                recipe_mapping
                if isinstance(recipe_mapping, Mapping)
                else {}
            )
            recipe_hash = str(
                config_mapping.get("execution_recipe_hash")
                or config_mapping.get("recipe_hash")
                or recipe_mapping.get("recipe_hash")
                or ""
            ).strip()
            producer_id = str(
                getattr(record, "processor_id", "")
                or provenance_mapping.get("producer_id")
                or ""
            ).strip()
            producer_revision = str(
                provenance_mapping.get("implementation_id")
                or provenance_mapping.get("runtime_id")
                or ""
            ).strip()
            stream_id = str(
                provenance_mapping.get("stream_id") or "primary"
            ).strip()
            try:
                synchronization_generation = int(
                    provenance_mapping.get(
                        "synchronization_generation",
                        0,
                    )
                    or 0
                )
            except (TypeError, ValueError):
                synchronization_generation = 0
            output_schema = self._resolve_output_schema(
                run_id,
                selected_output_kind=(
                    selection.output_kind
                    if selection is not None
                    else ""
                ),
            )
            if (
                self._require_output_schema_presentation
                and output_schema is None
            ):
                return SequenceResultPresentation(
                    context_digest=context.digest,
                    run_id=run_id,
                    status=SequencePresentationStatus.UNAVAILABLE,
                    viewport_start=viewport_start,
                    viewport_end=viewport_end,
                    anchor_frame=anchor_frame,
                    message=(
                        translate(
                            "CVMessages",
                            "Run не содержит полной persisted output schema для "
                            "table/plot/trajectory presentation.",
                        )
                    ),
                    run_status=run_status,
                    viewport_clipped=(
                        viewport_start > scope.start_frame
                        or viewport_end < scope.end_frame
                    ),
                )
            viewport = tuple(
                projector(
                    run_id,
                    timeline_id=context.timeline_id,
                    timeline_revision=context.timeline_revision,
                    start_frame=viewport_start,
                    end_frame=viewport_end,
                    max_points=budget,
                    require_indexed=True,
                )
            )
            boolean_viewport = None
            if (
                output_schema is not None
                and output_schema.preferred_presentation is TemporalPresentationKind.PLOT
                and any(field.value_kind is TemporalValueKind.BOOLEAN
                        for field in output_schema.fields)
            ):
                # Exact Boolean evidence never follows numeric signal downsampling.
                # The viewport is already bounded to at most 1000 frames. Also
                # bound source entries in case multiple samples share one frame.
                entry_count = sum(
                    1 for entry in snapshot.get("entries", ())
                    if isinstance(entry, Mapping)
                    and isinstance(entry.get("timeline_placement"), Mapping)
                    and viewport_start <= int(entry["timeline_placement"].get(
                        "timeline_frame_index", -1)) <= viewport_end
                )
                if entry_count > 1000:
                    return SequenceResultPresentation(
                        context_digest=context.digest,
                        run_id=run_id,
                        status=SequencePresentationStatus.UNAVAILABLE,
                        viewport_start=viewport_start,
                        viewport_end=viewport_end,
                        anchor_frame=anchor_frame,
                        message="sequence_boolean_viewport_sample_budget_exceeded",
                        run_status=run_status,
                    )
                boolean_viewport = tuple(projector(
                    run_id,
                    timeline_id=context.timeline_id,
                    timeline_revision=context.timeline_revision,
                    start_frame=viewport_start,
                    end_frame=viewport_end,
                    max_points=None,
                    require_indexed=True,
                ))
            active_start, active_end = _active_query_bounds(
                selection,
                fallback_anchor=anchor_frame,
            )
            active = (
                viewport
                if (
                    viewport_start == active_start
                    and viewport_end == active_end
                )
                else tuple(
                    projector(
                        run_id,
                        timeline_id=context.timeline_id,
                        timeline_revision=context.timeline_revision,
                        start_frame=active_start,
                        end_frame=active_end,
                        max_points=None,
                        require_indexed=True,
                    )
                )
            )
            active_samples = tuple(
                _sample_projection(run_id, item)
                for item in active
            )
            timeline_points = tuple(
                _timeline_point(item)
                for item in viewport
            )
            output_presentation = (
                build_sequence_output_presentation(
                    output_schema,
                    input_ref=(
                        selection.input_ref
                        if selection is not None
                        else None
                    ),
                    viewport_projections=viewport,
                    boolean_projections=boolean_viewport,
                    active_projections=active,
                    fallback_anchor=anchor_frame,
                    run_id=run_id,
                    recipe_hash=recipe_hash,
                    producer_id=producer_id,
                    producer_revision=producer_revision,
                    stream_id=stream_id,
                    synchronization_generation=(
                        synchronization_generation
                    ),
                )
                if output_schema is not None
                else None
            )
        except (TemporalRunIndexUnavailableError, LookupError) as exc:
            return SequenceResultPresentation(
                context_digest=context.digest,
                run_id=run_id,
                status=SequencePresentationStatus.UNAVAILABLE,
                viewport_start=viewport_start,
                viewport_end=viewport_end,
                anchor_frame=anchor_frame,
                message=translate(
                    "CVMessages",
                    "Bounded-проекция недоступна ({exc}).",
                ).format(exc=exc),
            )
        except Exception as exc:
            return SequenceResultPresentation(
                context_digest=context.digest,
                run_id=run_id,
                status=SequencePresentationStatus.FAILED,
                viewport_start=viewport_start,
                viewport_end=viewport_end,
                anchor_frame=anchor_frame,
                message=translate("CVMessages", "Ошибка bounded-проекции ({exc}).").format(exc=exc),
            )

        has_observations = any(
            sample.observations
            for sample in active_samples
            if sample.timeline_frame_index == anchor_frame
        )
        has_issues = any(
            sample.issue_codes for sample in active_samples
        ) or any(point.issue_codes for point in timeline_points)
        if run_status in {"created", "running"}:
            presentation_status = SequencePresentationStatus.LOADING
            message = translate(
                "CVMessages",
                "Run ещё выполняется; показан доступный committed slice.",
            )
        elif (
            output_presentation is not None
            and output_presentation.status
            in {
                SequencePresentationStatus.UNAVAILABLE,
                SequencePresentationStatus.FAILED,
            }
        ):
            presentation_status = output_presentation.status
            message = output_presentation.message
        elif has_issues or run_status in {"partial", "cancelled", "failed"}:
            presentation_status = SequencePresentationStatus.PARTIAL
            message = (
                translate(
                    "CVMessages",
                    "Проекция содержит issues либо получена из неполного terminal run "
                    "({run_status}).",
                ).format(run_status=run_status or 'partial')
            )
        elif has_observations:
            if (
                output_presentation is not None
                and output_presentation.status
                in {
                    SequencePresentationStatus.PARTIAL,
                    SequencePresentationStatus.EMPTY,
                }
            ):
                presentation_status = output_presentation.status
                message = output_presentation.message
            else:
                presentation_status = SequencePresentationStatus.READY
                message = ""
        else:
            presentation_status = SequencePresentationStatus.EMPTY
            message = (
                translate(
                    "CVMessages",
                    "Для кадра {anchor_frame} нет observation payloads.",
                ).format(anchor_frame=anchor_frame)
            )
        return SequenceResultPresentation(
            context_digest=context.digest,
            run_id=run_id,
            status=presentation_status,
            viewport_start=viewport_start,
            viewport_end=viewport_end,
            anchor_frame=anchor_frame,
            active_samples=active_samples,
            timeline_points=timeline_points,
            output_presentation=output_presentation,
            message=message,
            run_status=run_status,
            downsampled=(
                viewport_end - viewport_start + 1 > budget
                and len(timeline_points) >= budget
            ),
            viewport_clipped=(
                viewport_start > scope.start_frame
                or viewport_end < scope.end_frame
            ),
        )

    def _resolve_output_schema(
        self,
        run_id: str,
        *,
        selected_output_kind: str = "",
    ) -> TemporalOutputSchema | None:
        schemas = self._output_schemas(run_id)
        requested = str(selected_output_kind or "").strip()
        candidates = (
            tuple(item for item in schemas if item.output_kind == requested)
            if requested
            else schemas
        )
        return next(
            (
                item
                for item in candidates
                if item.preferred_presentation
                in {
                    TemporalPresentationKind.TABLE,
                    TemporalPresentationKind.PLOT,
                    TemporalPresentationKind.TRAJECTORY,
                }
            ),
            None,
        )

    def _output_schemas(
        self,
        run_id: str,
    ) -> tuple[TemporalOutputSchema, ...]:
        getter = getattr(self._query_service, "get_run_provenance", None)
        if not callable(getter):
            return ()
        provenance = getter(run_id)
        raw_schemas = provenance.get("output_schemas")
        if not isinstance(raw_schemas, (tuple, list)):
            return ()
        return tuple(
            TemporalOutputSchema.from_mapping(item)
            for item in raw_schemas
            if isinstance(item, Mapping)
        )

    def _require_context_snapshot(
        self,
        context: SequenceContext,
        run_id: str,
        snapshot: Mapping[str, Any],
    ) -> None:
        project_ref = str(snapshot.get("project_ref") or "")
        if not project_ref and not self._allow_unbound_legacy:
            raise LookupError(f"Run {run_id!r} has no project binding.")
        if project_ref and project_ref != context.project_ref:
            raise LookupError(f"Run {run_id!r} belongs to another project.")
        if str(snapshot.get("timeline_id") or "") != context.timeline_id:
            raise LookupError(f"Run {run_id!r} belongs to another timeline.")
        try:
            revision = int(snapshot.get("timeline_revision", -1))
        except (TypeError, ValueError):
            revision = -1
        if revision != context.timeline_revision:
            raise LookupError(
                f"Run {run_id!r} belongs to another timeline revision."
            )


def _sample_projection(
    run_id: str,
    projection: object,
    *,
    output_schemas: Mapping[str, TemporalOutputSchema] | None = None,
    selected_output_kind: str = "",
) -> SequenceSampleProjection:
    frame_index = int(getattr(projection, "timeline_frame_index", -1))
    sequence_number = int(getattr(projection, "sequence_number", -1))
    observations = tuple(
        observation
        for observation in tuple(
            getattr(projection, "observations", ()) or ()
        )
        if (
            not selected_output_kind
            or str(
                getattr(observation, "output_kind", "") or ""
            )
            == selected_output_kind
        )
    )
    projected = tuple(
        _observation_projection(
            run_id,
            frame_index,
            sequence_number,
            index,
            observation,
            output_schema=(output_schemas.get(str(getattr(observation, "output_kind", "") or ""))
                           if output_schemas is not None else None),
        )
        for index, observation in enumerate(observations)
    )
    issue_codes = list(
        tuple(getattr(projection, "issue_codes", ()) or ())
    )
    if output_schemas is not None:
        for observation in observations:
            output_kind = str(
                getattr(observation, "output_kind", "") or ""
            )
            schema = output_schemas.get(output_kind)
            if schema is None:
                issue_codes.append("sequence_output_schema_unavailable")
                continue
            payload = getattr(observation, "payload", {})
            if not isinstance(payload, Mapping):
                issue_codes.append("sequence_output_payload_not_mapping")
                continue
            issue_codes.extend(
                sequence_output_contract_mismatches(
                    schema,
                    payload,
                    observation_empty=bool(
                        getattr(observation, "empty", False)
                    ),
                )
            )
    return SequenceSampleProjection(
        timeline_frame_index=frame_index,
        sequence_number=sequence_number,
        observations=projected,
        issue_codes=tuple(dict.fromkeys(issue_codes)),
    )


def _bounded_viewport(
    scope_start: int,
    scope_end: int,
    anchor_frame: int,
    budget: int,
) -> tuple[int, int]:
    """Center a bounded interactive viewport without changing run scope."""

    frame_budget = max(1, int(budget))
    if scope_end - scope_start + 1 <= frame_budget:
        return scope_start, scope_end
    half = frame_budget // 2
    start = max(scope_start, anchor_frame - half)
    end = min(scope_end, start + frame_budget - 1)
    start = max(scope_start, end - frame_budget + 1)
    return start, end


def _active_query_bounds(
    selection: SequenceSelection | None,
    *,
    fallback_anchor: int,
) -> tuple[int, int]:
    input_ref = selection.input_ref if selection is not None else None
    if isinstance(input_ref, SequenceFramePairRef):
        return (
            input_ref.reference.timeline_frame_index,
            input_ref.target.timeline_frame_index,
        )
    if isinstance(input_ref, SequenceWindowRef):
        return (
            input_ref.first.timeline_frame_index,
            input_ref.last.timeline_frame_index,
        )
    if isinstance(input_ref, SequenceTimelineSampleRef):
        frame = input_ref.timeline_frame_index
        return frame, frame
    anchor = max(0, int(fallback_anchor))
    return anchor, anchor


def _selection_contract_issue(
    selection: SequenceSelection | None,
    *,
    context: SequenceContext,
    run_id: str,
) -> str:
    if selection is None:
        return ""
    if selection.context_digest != context.digest:
        return "Sequence presentation selection belongs to stale context."
    if selection.run_id != run_id:
        return "Sequence presentation selection belongs to another run."
    scope = context.scope
    frame = selection.timeline_frame_index
    if (
        scope is None
        or frame < scope.start_frame
        or frame > scope.end_frame
    ):
        return "Sequence presentation selection is outside the active scope."
    input_ref = selection.input_ref
    if input_ref is None:
        return ""
    input_start, input_end = _active_query_bounds(
        selection,
        fallback_anchor=frame,
    )
    if input_start < scope.start_frame or input_end > scope.end_frame:
        return "Typed pair/window selection is outside the active scope."
    input_anchor = (
        input_ref.anchor.timeline_frame_index
        if isinstance(input_ref, (SequenceFramePairRef, SequenceWindowRef))
        else input_ref.timeline_frame_index
    )
    if input_anchor != frame:
        return (
            "Typed pair/window selection anchor does not match the shared "
            "selection frame."
        )
    return ""


def _timeline_point(projection: object) -> SequenceTimelinePoint:
    observations = tuple(getattr(projection, "observations", ()) or ())
    return SequenceTimelinePoint(
        timeline_frame_index=int(
            getattr(projection, "timeline_frame_index", -1)
        ),
        sequence_number=int(getattr(projection, "sequence_number", -1)),
        observation_count=len(observations),
        output_kinds=tuple(
            str(getattr(item, "output_kind", "") or "")
            for item in observations
        ),
        issue_codes=tuple(
            getattr(projection, "issue_codes", ()) or ()
        ),
    )


def _observation_projection(
    run_id: str,
    timeline_frame_index: int,
    sequence_number: int,
    observation_index: int,
    observation: object,
    *,
    output_schema: TemporalOutputSchema | None = None,
) -> SequenceObservationProjection:
    payload = getattr(observation, "payload", {})
    payload_mapping = payload if isinstance(payload, Mapping) else {}
    preview, truncated = _bounded_payload_preview(payload_mapping)
    source_frame_ref = getattr(observation, "source_frame_ref", None)
    output_kind = str(getattr(observation, "output_kind", "") or "")
    entity_ref = _first_identity(
        payload_mapping,
        ("track_id", "entity_id", "object_id", "pose_id", "event_id"),
    )
    state = _first_identity(
        payload_mapping,
        ("state", "status", "tracking_state", "quality_state"),
    )
    confidence = _finite_float(
        next(
            (
                payload_mapping[key]
                for key in ("confidence", "score", "probability")
                if key in payload_mapping
            ),
            None,
        )
    )
    spatial_geometry = _spatial_geometry_projection(payload_mapping)
    return SequenceObservationProjection(
        observation_ref=(
            f"{run_id}:{timeline_frame_index}:{sequence_number}:"
            f"{observation_index}"
        ),
        source_frame_ref=source_frame_ref,
        sequence_number=int(
            getattr(observation, "sequence_number", sequence_number)
        ),
        output_kind=output_kind,
        empty=bool(getattr(observation, "empty", False)),
        payload_preview=preview,
        entity_ref=entity_ref,
        state=state,
        confidence=confidence,
        payload_truncated=truncated,
        spatial_geometry=spatial_geometry,
        typed_values=project_scalar_evidence(output_schema, payload,
                                             empty=bool(getattr(observation, "empty", False))),
    )


def _first_identity(payload: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _timeline_by_sequence(
    snapshot: Mapping[str, Any],
    run_id: str,
) -> dict[int, int]:
    timeline_by_sequence: dict[int, int] = {}
    entries = snapshot.get("entries") or ()
    if not isinstance(entries, (list, tuple)):
        return timeline_by_sequence
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        placement = entry.get("timeline_placement")
        if not isinstance(placement, Mapping):
            continue
        try:
            sequence_number = int(entry["sequence_number"])
            timeline_frame = int(placement["timeline_frame_index"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if sequence_number < 0 or timeline_frame < 0:
            continue
        if sequence_number in timeline_by_sequence:
            raise TemporalRunStoreError(
                f"Duplicate sequence placement in run {run_id!r}."
            )
        timeline_by_sequence[sequence_number] = timeline_frame
    return timeline_by_sequence


def _finite_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        normalized = float(value)
        return normalized if math.isfinite(normalized) else None
    return None


def _spatial_geometry_projection(
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Expose only explicitly contracted, bounded spatial geometry."""

    geometry = payload.get("geometry")
    if isinstance(geometry, Mapping):
        kind = str(geometry.get("kind") or geometry.get("type") or "").strip()
        space = str(
            geometry.get("coordinate_space")
            or geometry.get("space")
            or ""
        ).strip()
        bbox = _bounded_bbox_values(
            geometry.get("bbox") or geometry.get("box")
        )
        if kind in {"bbox", "bbox_xywh"} and space and bbox is not None:
            return {
                "kind": "bbox_xywh",
                "coordinate_space": space,
                "bbox": bbox,
                "contract": _coordinate_contract_summary(geometry),
            }
    spatial_contract = payload.get("spatial_coordinate_contract")
    if (
        isinstance(spatial_contract, Mapping)
        and str(spatial_contract.get("space") or "").strip()
    ):
        regions = []
        for item in tuple(payload.get("regions") or ())[:64]:
            if not isinstance(item, Mapping):
                continue
            bbox = _bounded_bbox_values(
                item.get("bbox") or item.get("box")
            )
            raw_outline = item.get("outline")
            outline = _bounded_outline_values(raw_outline)
            if bbox is None and outline is None:
                continue
            if raw_outline not in (None, (), []) and outline is None:
                continue
            if bbox is None and _bbox_from_outline(outline) is None:
                continue
            region = {
                "bbox": (
                    bbox
                    if bbox is not None
                    else _bbox_from_outline(outline)
                ),
                "track_id": str(item.get("track_id") or ""),
                "label": str(
                    item.get("label")
                    or item.get("class_name")
                    or item.get("detection_id")
                    or ""
                ),
                "state": str(item.get("state") or ""),
                "confidence": _finite_float(
                    item.get("confidence")
                ),
            }
            if outline is not None:
                region["outline"] = outline
            regions.append(region)
        vectors = []
        for item in tuple(payload.get("vectors") or ())[:256]:
            if not isinstance(item, Mapping):
                continue
            try:
                values = {
                    key: float(item[key])
                    for key in ("x", "y", "dx", "dy")
                }
            except (KeyError, TypeError, ValueError):
                continue
            if not all(math.isfinite(value) for value in values.values()):
                continue
            vectors.append(values)
        if regions or vectors:
            return {
                "kind": "overlay",
                "coordinate_space": str(spatial_contract["space"]),
                "regions": regions,
                "vectors": vectors,
                "contract": _coordinate_contract_summary(
                    spatial_contract
                ),
            }
    bbox = payload.get("bbox")
    contract = payload.get("bbox_coordinate_contract")
    if (
        isinstance(bbox, (list, tuple))
        and len(bbox) == 4
        and isinstance(contract, Mapping)
        and str(contract.get("space") or "").strip()
    ):
        normalized_bbox = _bounded_bbox_values(bbox)
        if normalized_bbox is None:
            return {}
        return {
            "kind": "bbox_xywh",
            "coordinate_space": str(contract["space"]),
            "bbox": normalized_bbox,
            "contract": _coordinate_contract_summary(contract),
        }
    return {}


def _bounded_outline_values(value: object) -> list[list[float]] | None:
    if not isinstance(value, (list, tuple)) or not (3 <= len(value) <= 128):
        return None
    points: list[list[float]] = []
    for point in value:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            return None
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(x) or not math.isfinite(y):
            return None
        points.append([x, y])
    return points


def _bbox_from_outline(
    outline: list[list[float]] | None,
) -> list[float] | None:
    if not outline:
        return None
    xs = [point[0] for point in outline]
    ys = [point[1] for point in outline]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1 - x0, y1 - y0]


def _bounded_bbox_values(value: object) -> list[float] | None:
    if isinstance(value, Mapping):
        values = (
            value.get("x"),
            value.get("y"),
            value.get("width", value.get("w")),
            value.get("height", value.get("h")),
        )
    elif isinstance(value, (list, tuple)) and len(value) == 4:
        values = value
    else:
        return None
    try:
        normalized = [float(item) for item in values]
    except (TypeError, ValueError):
        return None
    if (
        not all(math.isfinite(item) for item in normalized)
        or normalized[2] <= 0
        or normalized[3] <= 0
    ):
        return None
    return normalized


def _coordinate_contract_summary(
    value: Mapping[str, Any],
) -> Mapping[str, Any]:
    size = value.get("image_size_px")
    normalized_size = {}
    if isinstance(size, Mapping):
        try:
            width = int(size.get("width", size.get("w", 0)))
            height = int(size.get("height", size.get("h", 0)))
        except (TypeError, ValueError):
            width = height = 0
        if width > 0 and height > 0:
            normalized_size = {"width": width, "height": height}
    return {
        key: item
        for key, item in {
            "space": str(
                value.get("coordinate_space")
                or value.get("space")
                or ""
            ),
            "units": str(value.get("units") or ""),
            "origin": str(value.get("origin") or ""),
            "image_size_px": normalized_size,
        }.items()
        if item
    }


def _bounded_payload_preview(
    payload: Mapping[str, Any],
    *,
    max_chars: int = 480,
) -> tuple[str, bool]:
    truncated = [False]
    normalized = _bounded_json_value(payload, depth=0, truncated=truncated)
    text = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    if len(text) > max_chars:
        truncated[0] = True
        text = text[: max_chars - 1] + "…"
    return text, truncated[0]


def _bounded_json_value(
    value: object,
    *,
    depth: int,
    truncated: list[bool],
) -> object:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        if len(value) > 160:
            truncated[0] = True
            return value[:159] + "…"
        return value
    if isinstance(value, Mapping):
        if depth >= 3:
            truncated[0] = True
            return f"<{type(value).__name__}>"
        items = sorted(
            ((str(key), item) for key, item in value.items()),
            key=lambda item: item[0],
        )
        if len(items) > 12:
            truncated[0] = True
        return {
            key: _bounded_json_value(
                item,
                depth=depth + 1,
                truncated=truncated,
            )
            for key, item in items[:12]
        }
    if isinstance(value, (tuple, list, set, frozenset)):
        if depth >= 3:
            truncated[0] = True
            return f"<{type(value).__name__}>"
        items = list(value)
        if isinstance(value, (set, frozenset)):
            items.sort(key=repr)
        if len(items) > 8:
            truncated[0] = True
        return [
            _bounded_json_value(
                item,
                depth=depth + 1,
                truncated=truncated,
            )
            for item in items[:8]
        ]
    shape = getattr(value, "shape", None)
    if shape is not None:
        truncated[0] = True
        return {
            "type": type(value).__name__,
            "shape": [int(item) for item in tuple(shape)],
            "dtype": str(getattr(value, "dtype", "")),
        }
    truncated[0] = True
    text = str(value)
    return text if len(text) <= 160 else text[:159] + "…"
