"""Qt-free state projection for the sequence workspace."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from ..contracts import (
    SequenceActiveInput,
    SequenceAuthoringStateSnapshot,
    SequenceBaselineRef,
    SequenceContext,
    SequenceEvidenceHandoffState,
    SequenceMethodCardSnapshot,
    SequencePresentationStatus,
    SequenceResultInventory,
    SequenceResultPresentation,
    SequenceQualificationRecordProjection,
    SequenceRunDetail,
    SequenceRunComparison,
    SequenceRunRow,
    SequenceSampleComparison,
    SequenceSelection,
    SequenceTimelineSampleRef,
    SequenceTaskProfileSnapshot,
    SequenceTrackRow,
    SequenceWorkspaceSnapshot,
    SequenceFramePairRef,
    SequenceWindowRef,
)
from ..experiment_manifest import (
    SequenceExperimentLibrarySnapshot,
    SequenceExperimentManifest,
)
from ..input_focus import (
    default_sequence_input_policy,
    resolve_sequence_active_input,
)
from ..profile_projection import (
    GENERAL_SEQUENCE_PROFILE_ID,
    GENERAL_TRACKING_PROFILE_ID,
    build_default_sequence_profiles,
    project_temporal_providers,
)
from .selection import SequenceSelectionCoordinator
from screph_process.messages import translate

if TYPE_CHECKING:
    from screen_selector.cv.tracking.candidates import (
        TrackingCandidateProjection,
    )
    from screen_selector.cv.tracking.quality import TrackingQualityProjection


sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")


class SequenceRunQueryLike(Protocol):
    def prepare_immutable_experiment_file_read(self, authority): ...

    def list_context_runs(
        self,
        context: SequenceContext,
    ) -> tuple[tuple[SequenceRunRow, ...], tuple[str, ...]]: ...

    def get_context_run_detail(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceRunDetail: ...

    def get_context_track_inventory(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> tuple[SequenceTrackRow, ...]: ...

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
    ) -> SequenceResultInventory: ...


class SequenceExperimentLike(Protocol):
    def pin_baseline(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceBaselineRef: ...

    def compare_runs(
        self,
        context: SequenceContext,
        baseline_ref: SequenceBaselineRef,
        candidate_run_id: str,
        *,
        limit: int = 200,
    ) -> SequenceRunComparison: ...

    def compare_selected_input(
        self,
        context: SequenceContext,
        baseline_ref: SequenceBaselineRef,
        run_comparison: SequenceRunComparison,
        selection: SequenceSelection,
        candidate_presentation: SequenceResultPresentation,
    ) -> SequenceSampleComparison | None: ...

    def build_manifest(
        self,
        context: SequenceContext,
        baseline_ref: SequenceBaselineRef,
        run_comparison: SequenceRunComparison,
        selection: SequenceSelection,
        sample_comparison: SequenceSampleComparison,
    ) -> SequenceExperimentManifest: ...


class SequenceExperimentPersistenceLike(Protocol):
    def issue_experiment_read(self, context: SequenceContext, experiment_id: str): ...

    def load(
        self,
        context: SequenceContext,
    ) -> SequenceExperimentLibrarySnapshot: ...

    def save(
        self,
        context: SequenceContext,
        manifest: SequenceExperimentManifest,
    ) -> SequenceExperimentLibrarySnapshot: ...


class SequenceQualificationLike(Protocol):
    def project(
        self,
        manifest: SequenceExperimentManifest,
    ) -> SequenceQualificationRecordProjection: ...


class SequenceEvidenceHandoffLike(Protocol):
    def export(
        self,
        context: SequenceContext,
        profile: SequenceTaskProfileSnapshot,
        run_detail: SequenceRunDetail,
        selection: SequenceSelection,
        presentation: SequenceResultPresentation,
        path: object,
    ) -> object: ...


class SequenceTrackingCandidateLike(Protocol):
    def project(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> TrackingCandidateProjection: ...


class SequenceTrackingQualityLike(Protocol):
    def project(
        self,
        candidates: TrackingCandidateProjection,
        *,
        context: SequenceContext | None = None,
    ) -> TrackingQualityProjection: ...


class SequenceWorkspaceViewModel:
    """Owns transient selection; durable data stays in owner services."""

    def __init__(
        self,
        provider_descriptors: Callable[[], Iterable[object]],
        run_query: SequenceRunQueryLike,
        *,
        profiles: tuple[SequenceTaskProfileSnapshot, ...] | None = None,
        selection_coordinator: SequenceSelectionCoordinator | None = None,
        defer_presentation_queries: bool = False,
        experiment_adapter: SequenceExperimentLike | None = None,
        experiment_persistence: SequenceExperimentPersistenceLike | None = None,
        qualification_adapter: SequenceQualificationLike | None = None,
        evidence_handoff: SequenceEvidenceHandoffLike | None = None,
        tracking_candidate_adapter: SequenceTrackingCandidateLike | None = None,
        tracking_quality_adapter: SequenceTrackingQualityLike | None = None,
    ) -> None:
        self._provider_descriptors = provider_descriptors
        self._run_query = run_query
        self._selection_coordinator = (
            selection_coordinator or SequenceSelectionCoordinator()
        )
        self._defer_presentation_queries = bool(
            defer_presentation_queries
        )
        self._experiment_adapter = experiment_adapter
        self._experiment_persistence = experiment_persistence
        self._qualification_adapter = qualification_adapter
        self._evidence_handoff = evidence_handoff
        self._tracking_candidate_adapter = tracking_candidate_adapter
        self._tracking_quality_adapter = tracking_quality_adapter
        self._profiles = profiles or build_default_sequence_profiles()
        self._selected_profile_id = (
            self._profiles[0].profile_id
            if self._profiles
            else GENERAL_SEQUENCE_PROFILE_ID
        )
        self._selected_provider_id = ""
        self._selected_run_id = ""
        self._context: SequenceContext | None = None
        self._all_methods: tuple[SequenceMethodCardSnapshot, ...] = ()
        self._retained_selected_method: SequenceMethodCardSnapshot | None = None
        self._authoring_states: dict[
            str,
            SequenceAuthoringStateSnapshot,
        ] = {}
        self._all_runs: tuple[SequenceRunRow, ...] = ()
        self._selected_run_detail: SequenceRunDetail | None = None
        self._tracks: tuple[SequenceTrackRow, ...] = ()
        self._tracking_candidates: TrackingCandidateProjection | None = None
        self._tracking_quality: TrackingQualityProjection | None = None
        self._result_inventory: SequenceResultInventory | None = None
        self._active_input: SequenceActiveInput | None = None
        self._presentation: SequenceResultPresentation | None = None
        self._presentation_viewport: tuple[int, int] | None = None
        self._baseline_ref: SequenceBaselineRef | None = None
        self._comparison: SequenceRunComparison | None = None
        self._sample_comparison: SequenceSampleComparison | None = None
        self._experiment_library: SequenceExperimentLibrarySnapshot | None = (
            None
        )
        self._experiment_read = None
        self._experiment_read_scope = None
        self._experiment_read_request = None
        self._qualification_records: tuple[
            SequenceQualificationRecordProjection,
            ...,
        ] = ()
        self._evidence_handoff_outcome: tuple[
            tuple[str, str, int, str],
            SequenceEvidenceHandoffState,
        ] | None = None
        self._base_messages: tuple[str, ...] = ()
        self._messages: tuple[str, ...] = ()
        self._last_selection_log_run_id = ""
        self._last_presentation_log_signature: tuple[object, ...] = ()
        self._last_presentation_error_signature: tuple[str, str, str] = ()

    @property
    def context(self) -> SequenceContext | None:
        return self._context

    @property
    def selected_method(self) -> SequenceMethodCardSnapshot | None:
        for card in self._profile_methods():
            if card.provider_id == self._selected_provider_id:
                return card
        return None

    def method_catalog(self) -> tuple[SequenceMethodCardSnapshot, ...]:
        """Read every owner-projected method without changing the task profile."""
        return self._all_methods

    @property
    def selection(self) -> SequenceSelection | None:
        return self._selection_coordinator.selection

    @property
    def presentation(self) -> SequenceResultPresentation | None:
        return self._presentation

    @property
    def result_inventory(self) -> SequenceResultInventory | None:
        return self._result_inventory

    def selected_runtime_evidence_ref(self):
        """Resolve the selected run through the public owner handoff contract."""

        if self._context is None or not self._selected_run_id:
            raise LookupError("No Temporal run is selected")
        builder = getattr(
            self._run_query,
            "build_context_runtime_evidence_ref",
            None,
        )
        if not callable(builder):
            raise RuntimeError(
                "Sequence result owner does not support Runtime evidence handoff"
            )
        return builder(self._context, self._selected_run_id)

    @property
    def active_input(self) -> SequenceActiveInput | None:
        return self._active_input

    @property
    def presentation_queries_deferred(self) -> bool:
        return self._defer_presentation_queries

    @property
    def baseline_ref(self) -> SequenceBaselineRef | None:
        return self._baseline_ref

    @property
    def comparison(self) -> SequenceRunComparison | None:
        return self._comparison

    @property
    def sample_comparison(self) -> SequenceSampleComparison | None:
        return self._sample_comparison

    @property
    def experiment_library(
        self,
    ) -> SequenceExperimentLibrarySnapshot | None:
        return self._experiment_library

    @property
    def qualification_records(
        self,
    ) -> tuple[SequenceQualificationRecordProjection, ...]:
        return self._qualification_records

    @property
    def evidence_handoff_state(self) -> SequenceEvidenceHandoffState:
        eligibility = self._evidence_handoff_eligibility()
        outcome = self._evidence_handoff_outcome
        if (
            eligibility.eligible
            and outcome is not None
            and outcome[0] == self._evidence_handoff_key()
        ):
            return outcome[1]
        return eligibility

    def refresh(self, context: SequenceContext) -> SequenceWorkspaceSnapshot:
        previous = self.snapshot() if self._context is not None else None
        if self._context is not None and self._context.digest != context.digest:
            self._experiment_read = None
            self._experiment_read_scope = None
            self._experiment_read_request = None
        previous_viewport = self._presentation_viewport
        if self._is_playhead_only_refresh(context):
            previous_run_id = self._selected_run_id
            self._context = context
            self._authoring_states = {
                provider_id: state
                for provider_id, state in self._authoring_states.items()
                if state.context_digest == context.digest
            }
            self._refresh_method_catalog()
            self._apply_authoring_projections()
            self._messages = self._base_messages
            self._normalize_selection()
            self._refresh_active_input()
            self._selection_coordinator.bind_context(
                context,
                run_id=self._selected_run_id,
                input_ref=self._presentation_input_ref(),
            )
            self._presentation = None
            self._presentation_viewport = None
            self._sample_comparison = None
            if self._selected_run_id != previous_run_id:
                self._load_selected_run_detail()
            self._maybe_load_selected_presentation()
            return self.snapshot()

        self._context = context
        self._validate_baseline_context()
        self._refresh_experiment_library()
        self._authoring_states = {
            provider_id: state
            for provider_id, state in self._authoring_states.items()
            if state.context_digest == context.digest
        }
        self._refresh_method_catalog()
        self._apply_authoring_projections()
        self._all_runs, query_messages = self._run_query.list_context_runs(context)
        messages = list(query_messages)
        if not context.source_ready:
            messages.append(
                translate(
                    "CVMessages",
                    "Добавьте или захватите кадры: источник последовательности пока пуст.",
                )
            )
        self._base_messages = tuple(messages)
        self._messages = self._base_messages
        self._normalize_selection()
        self._refresh_active_input()
        self._selection_coordinator.bind_context(
            context,
            run_id=self._selected_run_id,
            input_ref=self._presentation_input_ref(),
        )
        self._load_selected_run_detail()
        self._maybe_load_selected_presentation()
        if (self._defer_presentation_queries and previous is not None
                and previous.context == context
                and previous.selected_run_id == self._selected_run_id
                and previous.selected_run_detail == self._selected_run_detail
                and previous.baseline_ref == self._baseline_ref
                and previous.comparison == self._comparison
                and previous.selection == self._selection_coordinator.selection):
            # Fresh owner metadata still matches the accepted asynchronous query.
            # A command read must not discard that query merely by rereading it.
            self._presentation = previous.presentation
            self._sample_comparison = previous.sample_comparison
            self._presentation_viewport = previous_viewport
        return self.snapshot()

    def invalidate_context(self) -> None:
        """Atomically forget project-bound transient state before a refresh."""

        self._context = None
        self._authoring_states = {}
        self._all_methods = ()
        self._retained_selected_method = None
        self._all_runs = ()
        self._selected_run_id = ""
        self._selected_run_detail = None
        self._tracks = ()
        self._tracking_candidates = None
        self._tracking_quality = None
        self._result_inventory = None
        self._active_input = None
        self._presentation = None
        self._presentation_viewport = None
        self._baseline_ref = None
        self._comparison = None
        self._sample_comparison = None
        self._experiment_library = None
        self._experiment_read = None
        self._experiment_read_scope = None
        self._experiment_read_request = None
        self._qualification_records = ()
        self._evidence_handoff_outcome = None
        self._base_messages = ()
        self._messages = ()
        self._last_selection_log_run_id = ""
        self._last_presentation_log_signature = ()
        self._last_presentation_error_signature = ()
        self._selection_coordinator.unbind_context()

    def apply_authoring_state(
        self,
        state: SequenceAuthoringStateSnapshot,
    ) -> SequenceWorkspaceSnapshot:
        """Project an exact CV-host publication into the matching method card."""

        if not isinstance(state, SequenceAuthoringStateSnapshot):
            raise TypeError(
                "state must be a SequenceAuthoringStateSnapshot."
            )
        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        if state.context_digest != self._context.digest:
            raise RuntimeError(
                "Sequence authoring state belongs to a stale context."
            )
        method = next(
            (
                item
                for item in self._all_methods
                if item.provider_id == state.provider_id
            ),
            None,
        )
        if (method is None and self._retained_selected_method is not None
                and self._retained_selected_method.provider_id == state.provider_id):
            method = self._retained_selected_method
        if method is None or method.method_id != state.method_id:
            raise LookupError(
                "Sequence authoring state belongs to an unknown method."
            )
        previous = self._authoring_states.get(state.provider_id)
        if (
            previous is not None
            and state.authoring_revision <= previous.authoring_revision
        ):
            raise RuntimeError(
                "Out-of-order Sequence authoring projection was rejected."
            )
        self._authoring_states[state.provider_id] = state
        self._apply_authoring_projections()
        return self.snapshot()

    def select_profile(self, profile_id: str) -> SequenceWorkspaceSnapshot:
        if profile_id not in {item.profile_id for item in self._profiles}:
            raise LookupError(f"Unknown sequence profile: {profile_id}")
        self._selected_profile_id = profile_id
        self._normalize_selection()
        self._refresh_active_input()
        self._messages = self._base_messages
        if self._context is not None:
            self._selection_coordinator.bind_context(
                self._context,
                run_id=self._selected_run_id,
                input_ref=self._presentation_input_ref(),
            )
        self._load_selected_run_detail()
        self._maybe_load_selected_presentation()
        return self.snapshot()

    def select_provider(self, provider_id: str) -> SequenceWorkspaceSnapshot:
        if provider_id not in {
            item.provider_id for item in self._profile_methods()
        }:
            raise LookupError(
                f"Provider {provider_id!r} is not part of the active profile."
            )
        self._selected_provider_id = provider_id
        if self._retained_selected_method is not None and provider_id != self._retained_selected_method.provider_id:
            self._retained_selected_method = None
        self._refresh_active_input()
        if self._context is not None:
            self._selection_coordinator.bind_context(
                self._context,
                run_id=self._selected_run_id,
                input_ref=self._presentation_input_ref(),
            )
        self._presentation = None
        self._maybe_load_selected_presentation()
        return self.snapshot()

    def select_run(self, run_id: str) -> SequenceWorkspaceSnapshot:
        if run_id and run_id not in {item.run_id for item in self._profile_runs()}:
            raise LookupError(f"Run {run_id!r} is not visible in the active context.")
        self._experiment_read = None
        self._experiment_read_scope = None
        self._selected_run_id = run_id
        self._experiment_read_request = None
        self._messages = self._base_messages
        if self._context is not None:
            self._selection_coordinator.bind_context(
                self._context,
                run_id=run_id,
                input_ref=self._presentation_input_ref(),
            )
        self._load_selected_run_detail()
        self._maybe_load_selected_presentation()
        if run_id and run_id != self._last_selection_log_run_id:
            self._last_selection_log_run_id = run_id
            method_input_pattern = (
                self._active_input.input_pattern.value
                if self._active_input is not None
                else "unavailable"
            )
            input_ref = (
                self._selection_coordinator.selection.input_ref
                if self._selection_coordinator.selection is not None
                else None
            )
            presentation_input_kind = (
                "pair"
                if isinstance(input_ref, SequenceFramePairRef)
                else "window"
                if isinstance(input_ref, SequenceWindowRef)
                else "sample"
                if input_ref is not None
                else "unavailable"
            )
            sequence_logger.info(
                "Sequence run selected in workspace: run_id=%s provider=%s "
                "method_input_pattern=%s presentation_input=%s "
                "presentation_status=%s",
                run_id,
                (
                    self._selected_run_detail.processor_id
                    if self._selected_run_detail is not None
                    else "unavailable"
                ),
                method_input_pattern,
                presentation_input_kind,
                (
                    self._presentation.status.value
                    if self._presentation is not None
                    else "unavailable"
                ),
            )
        return self.snapshot()

    def read_observation_window(self, run_id: str, **bounds):
        """Use the existing strict indexed, schema-checked result projection."""
        if self._context is None:
            raise RuntimeError("sequence_context_unavailable")
        query = getattr(self._run_query, "query_context_observation_window", None)
        if not callable(query):
            raise RuntimeError("sequence_indexed_observation_query_unavailable")
        return query(self._context, run_id, **bounds)

    def reload_tracking_review(self) -> SequenceWorkspaceSnapshot:
        """Re-read owner-backed tracking review without changing selection."""

        if (
            self._context is None
            or self._selected_profile_id != GENERAL_TRACKING_PROFILE_ID
            or not self._selected_run_id
        ):
            raise RuntimeError(
                "Tracking review projection is not active."
            )
        selected_entity = (
            self._selection_coordinator.selection.entity_ref
            if self._selection_coordinator.selection is not None
            else ""
        )
        self._tracking_candidates = None
        self._tracking_quality = None
        self._tracks = ()
        self._load_tracking_projections()
        if selected_entity and any(
            item.track_id == selected_entity for item in self._tracks
        ):
            self._selection_coordinator.select_entity(
                self._context,
                run_id=self._selected_run_id,
                entity_ref=selected_entity,
                output_kind=next(
                    item.output_kind
                    for item in self._tracks
                    if item.track_id == selected_entity
                ),
            )
        return self.snapshot()

    def load_tracking_mask_preview(self, track_id: str):
        """Lazily load one selected mask preview under the adapter budget."""

        if (
            self._context is None
            or self._selected_profile_id != GENERAL_TRACKING_PROFILE_ID
            or not self._selected_run_id
        ):
            raise RuntimeError("Tracking mask preview is not active.")
        normalized = str(track_id or "").strip()
        if not any(
            item.track_id == normalized
            and item.output_kind == "track_mask_observation"
            for item in self._tracks
        ):
            raise LookupError("Selected track is not a mask candidate.")
        loader = getattr(
            self._tracking_candidate_adapter,
            "load_mask_preview",
            None,
        )
        if not callable(loader):
            raise RuntimeError("Tracking mask preview adapter is unavailable.")
        return loader(
            self._context,
            self._selected_run_id,
            normalized,
        )

    def pin_selected_run_as_baseline(self) -> SequenceWorkspaceSnapshot:
        if self._context is None or not self._selected_run_id:
            raise RuntimeError("Select a run before pinning a baseline.")
        if self._experiment_adapter is None:
            raise RuntimeError("Sequence experiment adapter is not connected.")
        return self.set_baseline_run(self._selected_run_id)

    def validate_experiment_command(self, command: str, run_id: str = "") -> None:
        """Preview the existing owner guards without changing selection or artifacts."""
        if self._context is None:
            raise RuntimeError("sequence_context_unavailable")
        if command == "select_run":
            if run_id and run_id not in {row.run_id for row in self._profile_runs()}:
                raise LookupError("sequence_run_not_visible")
        elif command == "pin_baseline":
            if self._experiment_adapter is None or not self._selected_run_id:
                raise RuntimeError("sequence_baseline_run_required")
            self._experiment_adapter.pin_baseline(self._context, self._selected_run_id)
        elif command == "save_experiment":
            if not self.experiment_save_eligible:
                raise RuntimeError("sequence_exact_comparison_not_ready")
        elif command != "clear_baseline":
            raise ValueError("sequence_experiment_command_unknown")

    def set_baseline_run(self, run_id: str) -> SequenceWorkspaceSnapshot:
        """Restore/pin through the same immutable-run authority, preserving selection."""
        if self._context is None or self._experiment_adapter is None:
            raise RuntimeError("sequence_experiment_adapter_unavailable")
        self._baseline_ref = self._experiment_adapter.pin_baseline(self._context, run_id)
        self._refresh_comparison()
        self._sample_comparison = None
        self._maybe_load_selected_presentation()
        return self.snapshot()

    def clear_baseline(self) -> SequenceWorkspaceSnapshot:
        self._baseline_ref = None
        self._comparison = None
        self._sample_comparison = None
        return self.snapshot()

    @property
    def experiment_save_eligible(self) -> bool:
        selection = self._selection_coordinator.selection
        comparison = self._comparison
        sample = self._sample_comparison
        return bool(
            self._experiment_adapter is not None
            and self._experiment_persistence is not None
            and self._experiment_library is not None
            and self._experiment_library.status
            in {
                SequencePresentationStatus.EMPTY,
                SequencePresentationStatus.READY,
                SequencePresentationStatus.PARTIAL,
            }
            and self._context is not None
            and self._baseline_ref is not None
            and comparison is not None
            and comparison.status is SequencePresentationStatus.READY
            and comparison.input_compatible
            and not comparison.issue_codes
            and sample is not None
            and sample.status is SequencePresentationStatus.READY
            and not sample.issue_codes
            and selection is not None
            and isinstance(
                selection.input_ref,
                (SequenceTimelineSampleRef, SequenceFramePairRef, SequenceWindowRef),
            )
        )

    def save_current_comparison_as_experiment(
        self,
    ) -> SequenceWorkspaceSnapshot:
        if not self.experiment_save_eligible:
            raise RuntimeError(
                "Only a ready exact typed frame/pair/window comparison can be "
                "saved as an experiment."
            )
        assert self._context is not None
        assert self._baseline_ref is not None
        assert self._comparison is not None
        assert self._sample_comparison is not None
        selection = self._selection_coordinator.selection
        assert selection is not None
        assert self._experiment_adapter is not None
        assert self._experiment_persistence is not None
        manifest = self._experiment_adapter.build_manifest(
            self._context,
            self._baseline_ref,
            self._comparison,
            selection,
            self._sample_comparison,
        )
        self._experiment_library = self._experiment_persistence.save(
            self._context,
            manifest,
        )
        self._refresh_qualification_records()
        return self.snapshot()

    def open_saved_experiment(self, experiment_id: str) -> SequenceWorkspaceSnapshot:
        """Synchronous owner path for non-Qt consumers and component verification."""
        from ..adapters.experiment_read import read_saved_experiment

        request = self.prepare_saved_experiment_read(experiment_id)
        if request is None:
            return self.snapshot()
        try:
            result = read_saved_experiment(self._experiment_read_scope, self._run_query)
        except Exception as exc:
            return self.complete_saved_experiment_read(request.request_id, error=str(exc))
        return self.complete_saved_experiment_read(request.request_id, result)

    def prepare_saved_experiment_read(self, experiment_id: str):
        """GUI phase: issue immutable worker data and replace the visible read."""
        from ..adapters.experiment_read import SequenceExperimentFileReadRequest
        from ..contracts import SequenceExperimentReadPresentation

        if self._context is None or self._experiment_persistence is None:
            raise RuntimeError("Sequence experiment persistence is unavailable.")
        request_id = uuid4().hex
        self._experiment_read_request = None
        self._experiment_read_scope = None
        try:
            scope = self._experiment_persistence.issue_experiment_read(self._context, experiment_id)
            source = self._run_query.prepare_immutable_experiment_file_read(scope.authority)
            request = SequenceExperimentFileReadRequest(request_id, scope.manifest, source, self._context.digest)
        except Exception as exc:
            self._experiment_read = SequenceExperimentReadPresentation(
                experiment_id, SequencePresentationStatus.UNAVAILABLE, message=str(exc), request_id=request_id)
            return None
        self._experiment_read_scope = scope
        self._experiment_read_request = request
        self._experiment_read = SequenceExperimentReadPresentation(
            experiment_id, SequencePresentationStatus.LOADING, request_id=request_id)
        return request

    def complete_saved_experiment_read(self, request_id, result=None, error="", cancelled=False):
        """GUI phase: recheck the live owner and reject cancelled/stale delivery."""
        from ..contracts import SequenceExperimentReadPresentation

        request = self._experiment_read_request
        if self._context is None:
            return None
        if request is None or request.request_id != request_id:
            return self.snapshot()
        scope = self._experiment_read_scope
        self._experiment_read_request = None
        try:
            if self._context.digest != request.live_context_digest or scope is None:
                raise LookupError("Experiment read context changed before publication.")
            scope.authority.assert_current()
            if cancelled:
                status = SequencePresentationStatus.CANCELLED
                result = SequenceExperimentReadPresentation(request.manifest.experiment_id, status)
            elif error:
                raise LookupError(error)
            elif (not isinstance(result, SequenceExperimentReadPresentation)
                    or result.experiment_id != request.manifest.experiment_id
                    or result.status is not SequencePresentationStatus.READY
                    or result.origin_context is None
                    or result.origin_context.project_ref != request.manifest.project_ref
                    or result.origin_context.project_revision != request.manifest.project_revision
                    or result.origin_context.timeline_id != request.manifest.timeline_id
                    or result.origin_context.timeline_revision != request.manifest.timeline_revision
                    or result.baseline_presentation is None or result.candidate_presentation is None
                    or result.baseline_presentation.run_id != request.manifest.baseline.run_id
                    or result.candidate_presentation.run_id != request.manifest.candidate.run_id):
                raise ValueError("Experiment reader returned an invalid result identity.")
        except Exception as exc:
            self._experiment_read_scope = None
            self._experiment_read = SequenceExperimentReadPresentation(
                request.manifest.experiment_id, SequencePresentationStatus.UNAVAILABLE,
                message=str(exc), request_id=request.request_id)
        else:
            # Only the GUI owner correlates a verified delivery with its opening.
            self._experiment_read = replace(result, request_id=request.request_id)
            if cancelled:
                self._experiment_read_scope = None
        return self.snapshot()

    def cancel_saved_experiment_read(self):
        """Invalidate publication immediately, without waiting for file I/O."""
        from ..contracts import SequenceExperimentReadPresentation

        self._experiment_read_request = None
        self._experiment_read_scope = None
        if self._experiment_read is not None:
            self._experiment_read = SequenceExperimentReadPresentation(
                self._experiment_read.experiment_id, SequencePresentationStatus.CANCELLED,
                request_id=self._experiment_read.request_id)
        return self.snapshot() if self._context is not None else None

    def clear_saved_experiment(self) -> SequenceWorkspaceSnapshot | None:
        self._experiment_read_request = None
        self._experiment_read_scope = None
        self._experiment_read = None
        return self.snapshot() if self._context is not None else None

    def export_selected_evidence(self, path: object) -> object:
        """Publish exact typed evidence through the temporal export owner."""

        state = self._evidence_handoff_eligibility()
        if not state.eligible:
            raise RuntimeError(
                state.message
                or "Selected Sequence result is not eligible for export."
            )
        assert self._context is not None
        assert self._selected_run_detail is not None
        assert self._presentation is not None
        selection = self._selection_coordinator.selection
        assert selection is not None
        profile = self._selected_profile()
        assert profile is not None
        assert self._evidence_handoff is not None
        key = self._evidence_handoff_key()
        try:
            receipt = self._evidence_handoff.export(
                self._context,
                profile,
                self._selected_run_detail,
                selection,
                self._presentation,
                path,
            )
        except Exception as exc:
            self._evidence_handoff_outcome = (
                key,
                SequenceEvidenceHandoffState(
                    status=SequencePresentationStatus.FAILED,
                    eligible=True,
                    issue_codes=(
                        "sequence_evidence_handoff_export_failed",
                    ),
                    message=f"Evidence handoff failed ({exc}).",
                ),
            )
            raise
        receipt_path = str(getattr(receipt, "path", "") or "")
        file_sha256 = str(
            getattr(receipt, "file_sha256", "") or ""
        )
        byte_size = int(getattr(receipt, "byte_size", 0) or 0)
        self._evidence_handoff_outcome = (
            key,
            SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.READY,
                eligible=True,
                message=(
                    f"Typed evidence published: {receipt_path}"
                    if receipt_path
                    else "Typed evidence published."
                ),
                artifact_path=receipt_path,
                content_hash=file_sha256,
                byte_size=byte_size,
            ),
        )
        return receipt

    def presentation_request(
        self,
    ) -> tuple[SequenceContext, str, str] | None:
        if self._context is None or not self._selected_run_id:
            return None
        return (
            self._context,
            self._selected_run_id,
            self._context.digest,
        )

    def presentation_viewport(self) -> tuple[int, int] | None:
        return self._presentation_viewport

    def sample_comparison_request(
        self,
    ) -> tuple[
        SequenceBaselineRef,
        SequenceRunComparison,
        SequenceSelection,
    ] | None:
        selection = self._selection_coordinator.selection
        comparison = self._comparison
        baseline_ref = self._baseline_ref
        if (
            self._experiment_adapter is None
            or baseline_ref is None
            or comparison is None
            or selection is None
            or comparison.candidate_run_id == baseline_ref.run_id
            or comparison.candidate_run_id != self._selected_run_id
        ):
            return None
        return baseline_ref, comparison, selection

    def set_presentation_viewport(
        self,
        start_frame: int,
        end_frame: int,
    ) -> tuple[int, int]:
        """Set a bounded visible Timeline range without changing the scope."""

        if self._context is None or self._context.scope is None:
            raise RuntimeError("Sequence workspace has no bounded scope.")
        start = max(self._context.scope.start_frame, int(start_frame))
        end = min(self._context.scope.end_frame, int(end_frame))
        if end < start:
            raise ValueError("Timeline viewport is outside the Sequence scope.")
        self._presentation_viewport = (start, end)
        return self._presentation_viewport

    def load_presentation(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        viewport: tuple[int, int] | None = None,
        selection: SequenceSelection | None = None,
    ) -> SequenceResultPresentation | None:
        """Run the read-only query; safe for a background presentation worker."""

        getter = getattr(
            self._run_query,
            "query_context_presentation",
            None,
        )
        if not callable(getter):
            return None
        selection = (
            selection
            if selection is not None
            else self._selection_coordinator.selection
        )
        kwargs = {"selection": selection}
        if viewport is not None:
            kwargs["viewport"] = tuple(int(item) for item in viewport)
        try:
            return getter(context, run_id, **kwargs)
        except TypeError as exc:
            message = str(exc)
            if "selection" in message:
                kwargs.pop("selection", None)
                try:
                    return getter(context, run_id, **kwargs)
                except TypeError as retry_exc:
                    exc = retry_exc
                    message = str(retry_exc)
            # Compatibility query ports predating viewport projection remain
            # usable for the default anchor projection, but never get a full
            # scan fallback for a requested viewport.
            if viewport is not None and "viewport" in message:
                raise RuntimeError(
                    "Sequence query port does not support bounded viewport."
                ) from exc
            raise

    def load_sample_comparison(
        self,
        context: SequenceContext,
        run_id: str,
        candidate_presentation: SequenceResultPresentation | None,
        *,
        baseline_ref: SequenceBaselineRef,
        run_comparison: SequenceRunComparison,
        selection: SequenceSelection,
    ) -> SequenceSampleComparison | None:
        """Read the baseline through the same bounded presentation query."""

        if (
            self._experiment_adapter is None
            or candidate_presentation is None
        ):
            return None
        if (
            run_id != run_comparison.candidate_run_id
            or run_id != candidate_presentation.run_id
        ):
            raise RuntimeError(
                "Sample comparison candidate identity changed."
            )
        return self._experiment_adapter.compare_selected_input(
            context,
            baseline_ref,
            run_comparison,
            selection,
            candidate_presentation,
        )

    def apply_presentation(
        self,
        *,
        context_digest: str,
        run_id: str,
        presentation: SequenceResultPresentation | None,
        sample_comparison: SequenceSampleComparison | None = None,
    ) -> SequenceWorkspaceSnapshot:
        """Accept only the latest context/run-bound background result."""

        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        if (
            context_digest != self._context.digest
            or run_id != self._selected_run_id
        ):
            raise RuntimeError(
                "Sequence presentation belongs to a stale context or run."
            )
        if presentation is not None:
            if not isinstance(presentation, SequenceResultPresentation):
                raise TypeError(
                    "presentation must be a SequenceResultPresentation."
                )
            if (
                presentation.context_digest != context_digest
                or presentation.run_id != run_id
            ):
                raise RuntimeError(
                    "Sequence presentation identity does not match its request."
                )
        if sample_comparison is not None:
            if not isinstance(
                sample_comparison,
                SequenceSampleComparison,
            ):
                raise TypeError(
                    "sample_comparison must be a "
                    "SequenceSampleComparison."
                )
            if (
                self._baseline_ref is None
                or sample_comparison.baseline_ref != self._baseline_ref
                or sample_comparison.candidate_run_id != run_id
                or (
                    presentation is not None
                    and sample_comparison.anchor_frame
                    != presentation.anchor_frame
                )
            ):
                raise RuntimeError(
                    "Sample comparison identity does not match the "
                    "current baseline/presentation."
                )
        self._presentation = presentation
        self._sample_comparison = sample_comparison
        self._log_presentation_summary()
        return self.snapshot()

    def begin_presentation_load(
        self,
        *,
        context_digest: str,
        run_id: str,
        viewport: tuple[int, int] | None = None,
    ) -> SequenceWorkspaceSnapshot:
        return self._set_presentation_status(
            context_digest=context_digest,
            run_id=run_id,
            status=SequencePresentationStatus.LOADING,
            message=translate("CVMessages", "Bounded indexed viewport загружается."),
            viewport=viewport,
        )

    def fail_presentation_load(
        self,
        *,
        context_digest: str,
        run_id: str,
        message: str,
        viewport: tuple[int, int] | None = None,
    ) -> SequenceWorkspaceSnapshot:
        return self._set_presentation_status(
            context_digest=context_digest,
            run_id=run_id,
            status=SequencePresentationStatus.FAILED,
            message=str(message or "Presentation query failed."),
            viewport=viewport,
        )

    def select_timeline_frame(self, frame_index: int) -> SequenceWorkspaceSnapshot:
        """Update shared focus; Capture remains the authority for the playhead."""

        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        active_input = None
        method = self.selected_method
        if method is not None:
            policy = (
                method.input_policy
                or default_sequence_input_policy(method.input_pattern)
            )
            active_input = resolve_sequence_active_input(
                self._context,
                policy,
                anchor_frame=int(frame_index),
            )
        self._active_input = active_input
        self._selection_coordinator.select_timeline_frame(
            self._context,
            int(frame_index),
            input_ref=self._presentation_input_ref(
                anchor_frame=int(frame_index)
            ),
        )
        return self.snapshot()

    def input_navigation_anchor(self, step: int) -> int | None:
        """Resolve previous/next method input without mutating Capture state."""

        direction = int(step)
        if direction not in {-1, 1}:
            raise ValueError("Input navigation step must be -1 or 1.")
        active = self._active_input
        if active is None:
            return None
        return (
            active.previous_anchor_frame
            if direction < 0
            else active.next_anchor_frame
        )

    def select_observation(
        self,
        observation_ref: str,
    ) -> SequenceWorkspaceSnapshot:
        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        presentation = self._presentation
        if presentation is None:
            raise LookupError("No result presentation is available.")
        match = next(
            (
                observation
                for observation in presentation.active_observations
                if observation.observation_ref == observation_ref
            ),
            None,
        )
        if match is None:
            raise LookupError(
                f"Observation {observation_ref!r} is not in the active sample."
            )
        self._selection_coordinator.select_observation(
            self._context,
            run_id=presentation.run_id,
            timeline_frame_index=presentation.anchor_frame,
            observation=match,
        )
        return self.snapshot()

    def select_track(self, track_id: str) -> SequenceWorkspaceSnapshot:
        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        track = next(
            (item for item in self._tracks if item.track_id == track_id),
            None,
        )
        if track is None:
            raise LookupError(
                f"Track {track_id!r} is not in the active indexed inventory."
            )
        self._selection_coordinator.select_entity(
            self._context,
            run_id=self._selected_run_id,
            entity_ref=track.track_id,
            output_kind=track.output_kind,
        )
        return self.snapshot()

    def select_entity(
        self,
        entity_ref: str,
        *,
        output_kind: str = "",
    ) -> SequenceWorkspaceSnapshot:
        """Select a bounded result entity without assuming it is a track."""

        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        normalized_ref = str(entity_ref or "").strip()
        if not normalized_ref:
            raise ValueError("entity_ref must not be empty.")
        candidates = (
            self._presentation.active_observations
            if self._presentation is not None
            else ()
        )
        observation = next(
            (
                item
                for item in candidates
                if item.entity_ref == normalized_ref
                and (
                    not output_kind
                    or item.output_kind == str(output_kind)
                )
            ),
            None,
        )
        track = next(
            (item for item in self._tracks if item.track_id == normalized_ref),
            None,
        )
        inventory_entity = next(
            (
                item
                for item in (
                    self._result_inventory.entities
                    if self._result_inventory is not None
                    else ()
                )
                if item.entity_id == normalized_ref
                and (
                    not output_kind
                    or item.output_kind == str(output_kind)
                )
            ),
            None,
        )
        if observation is None and track is None and inventory_entity is None:
            raise LookupError(
                f"Entity {normalized_ref!r} is not in the bounded projection."
            )
        resolved_output_kind = (
            observation.output_kind
            if observation is not None
            else (
                track.output_kind
                if track is not None
                else inventory_entity.output_kind
            )
        )
        if (
            inventory_entity is not None
            and inventory_entity.is_event
        ):
            if inventory_entity.start_frame is None:
                raise RuntimeError(
                    "Typed event inventory does not provide a Timeline start."
                )
            self.select_timeline_frame(inventory_entity.start_frame)
        self._selection_coordinator.select_entity(
            self._context,
            run_id=self._selected_run_id,
            entity_ref=normalized_ref,
            output_kind=resolved_output_kind,
        )
        return self.snapshot()

    def select_issue(
        self,
        issue_code: str,
        *,
        timeline_frame_index: int,
        sequence_number: int,
    ) -> SequenceWorkspaceSnapshot:
        """Select one issue marker from the bounded Timeline projection."""

        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        if self._presentation is None:
            raise LookupError("No result presentation is available.")
        normalized_code = str(issue_code or "").strip()
        frame = int(timeline_frame_index)
        sequence = int(sequence_number)
        point = next(
            (
                item
                for item in self._presentation.timeline_points
                if item.timeline_frame_index == frame
                and item.sequence_number == sequence
                and normalized_code in item.issue_codes
            ),
            None,
        )
        if point is None:
            raise LookupError(
                "Issue is not part of the active bounded Timeline projection."
            )
        self._selection_coordinator.select_issue(
            self._context,
            run_id=self._presentation.run_id,
            timeline_frame_index=frame,
            sequence_number=sequence,
            issue_code=normalized_code,
        )
        return self.snapshot()

    def snapshot(self) -> SequenceWorkspaceSnapshot:
        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        if self._experiment_read_scope is not None:
            from ..contracts import SequenceExperimentReadPresentation
            try:
                if self._context.digest != self._experiment_read_scope.live_context_digest:
                    raise LookupError("Sequence context changed; saved experiment view was revoked.")
                self._experiment_read_scope.authority.assert_current()
            except Exception as exc:
                self._experiment_read = SequenceExperimentReadPresentation(
                    experiment_id=self._experiment_read_scope.manifest.experiment_id,
                    status=SequencePresentationStatus.UNAVAILABLE, message=str(exc),
                    request_id=self._experiment_read.request_id,
                )
                self._experiment_read_scope = None
                self._experiment_read_request = None
        return SequenceWorkspaceSnapshot(
            context=self._context,
            profiles=self._profiles,
            methods=self._profile_methods(),
            runs=self._profile_runs(),
            selected_profile_id=self._selected_profile_id,
            selected_run_detail=self._selected_run_detail,
            tracks=self._tracks,
            tracking_candidates=self._tracking_candidates,
            tracking_quality=self._tracking_quality,
            result_inventory=self._result_inventory,
            selected_provider_id=self._selected_provider_id,
            selected_run_id=self._selected_run_id,
            messages=self._messages,
            selection=self._selection_coordinator.selection,
            active_input=self._active_input,
            presentation=self._presentation,
            baseline_ref=self._baseline_ref,
            comparison=self._comparison,
            sample_comparison=self._sample_comparison,
            experiment_library=self._experiment_library,
            experiment_read=self._experiment_read,
            evidence_handoff=self.evidence_handoff_state,
            qualification_records=self._qualification_records,
        )

    def _selected_profile(self) -> SequenceTaskProfileSnapshot | None:
        return next(
            (
                item
                for item in self._profiles
                if item.profile_id == self._selected_profile_id
            ),
            None,
        )

    def _evidence_handoff_key(self) -> tuple[str, str, int, str]:
        selection = self._selection_coordinator.selection
        output = (
            self._presentation.output_presentation
            if self._presentation is not None
            else None
        )
        return (
            self._context.digest if self._context is not None else "",
            self._selected_run_id,
            selection.revision if selection is not None else -1,
            (
                f"{output.output_kind}:{output.view_kind.value}"
                if output is not None
                else ""
            ),
        )

    def _evidence_handoff_eligibility(
        self,
    ) -> SequenceEvidenceHandoffState:
        if self._evidence_handoff is None:
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_handoff_not_connected",
                ),
                message="Temporal evidence export owner is not connected.",
            )
        profile = self._selected_profile()
        if profile is None:
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=("sequence_profile_required",),
                message="Select a Sequence task profile.",
            )
        if profile.canonical_mapping_available:
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_requires_unmapped_output",
                ),
                message=(
                    "This profile declares canonical mapping; use its "
                    "owner-backed review/apply path."
                ),
            )
        detail = self._selected_run_detail
        if detail is None or not self._selected_run_id:
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.IDLE,
                eligible=False,
                issue_codes=("sequence_evidence_run_required",),
                message="Select a completed run for typed evidence export.",
            )
        if detail.status != "completed" or detail.stale:
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_completed_current_run_required",
                ),
                message=(
                    "Evidence handoff requires a completed non-stale run."
                ),
            )
        if (
            not _is_sha256(detail.input_snapshot_hash)
            or not _is_sha256(detail.config_hash)
            or not _is_sha256(detail.recipe_hash)
            or not detail.implementation_id
            or not detail.runtime_id
        ):
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_lineage_incomplete",
                ),
                message=(
                    "Run input/config/recipe/implementation lineage is "
                    "incomplete."
                ),
            )
        selection = self._selection_coordinator.selection
        if (
            selection is None
            or selection.context_digest != self._context.digest
            or selection.run_id != self._selected_run_id
            or not isinstance(
                selection.input_ref,
                (SequenceFramePairRef, SequenceWindowRef),
            )
        ):
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_pair_or_window_required",
                ),
                message=(
                    "Select an exact typed frame pair or bounded window."
                ),
            )
        presentation = self._presentation
        if presentation is None:
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.IDLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_presentation_required",
                ),
                message="Load the selected typed result presentation.",
            )
        if (
            presentation.context_digest != self._context.digest
            or presentation.run_id != self._selected_run_id
        ):
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_presentation_context_mismatch",
                ),
                message=(
                    "Typed result presentation belongs to another context."
                ),
            )
        if presentation.status is not SequencePresentationStatus.READY:
            return SequenceEvidenceHandoffState(
                status=presentation.status,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_presentation_not_ready",
                ),
                message=(
                    presentation.message
                    or "Typed result presentation is not ready."
                ),
            )
        output = presentation.output_presentation
        if (
            output is None
            or output.status is not SequencePresentationStatus.READY
            or output.issue_codes
        ):
            status = (
                output.status
                if output is not None
                else SequencePresentationStatus.UNAVAILABLE
            )
            return SequenceEvidenceHandoffState(
                status=status,
                eligible=False,
                issue_codes=(
                    tuple(output.issue_codes)
                    if output is not None and output.issue_codes
                    else (
                        "sequence_evidence_typed_output_not_ready",
                    )
                ),
                message=(
                    output.message
                    if output is not None and output.message
                    else "Schema-valid typed output is unavailable."
                ),
            )
        input_ref = selection.input_ref
        if isinstance(input_ref, SequenceFramePairRef):
            expected = (
                "pair",
                input_ref.reference.timeline_frame_index,
                input_ref.target.timeline_frame_index,
                input_ref.anchor.timeline_frame_index,
            )
        else:
            assert isinstance(input_ref, SequenceWindowRef)
            expected = (
                "window",
                input_ref.first.timeline_frame_index,
                input_ref.last.timeline_frame_index,
                input_ref.anchor.timeline_frame_index,
            )
        actual = (
            output.input_kind,
            output.input_start_frame,
            output.input_end_frame,
            output.anchor_frame,
        )
        if actual != expected:
            return SequenceEvidenceHandoffState(
                status=SequencePresentationStatus.UNAVAILABLE,
                eligible=False,
                issue_codes=(
                    "sequence_evidence_selection_contract_mismatch",
                ),
                message=(
                    "Typed output does not match the exact pair/window "
                    "selection."
                ),
            )
        return SequenceEvidenceHandoffState(
            status=SequencePresentationStatus.READY,
            eligible=True,
            message=(
                "Ready to publish exact typed evidence through the "
                "temporal export owner."
            ),
        )

    def _profile_methods(self) -> tuple[SequenceMethodCardSnapshot, ...]:
        methods = tuple(
            item
            for item in self._all_methods
            if self._selected_profile_id in item.profile_ids
        )
        retained = self._retained_selected_method
        if (retained is not None and retained.provider_id == self._selected_provider_id
                and self._selected_profile_id in retained.profile_ids):
            return (*methods, retained)
        return methods

    def _refresh_method_catalog(self) -> None:
        selected = self.selected_method
        self._all_methods = project_temporal_providers(self._provider_descriptors())
        self._retained_selected_method = None
        if (selected is not None
                and selected.provider_id not in {item.provider_id for item in self._all_methods}):
            # The selected authored subject survives a domain catalog change;
            # it is not contributed to the producer catalog for new selection.
            self._retained_selected_method = replace(
                selected,
                available=False,
                unavailable_reason=(
                    "Выбранная операция недоступна в текущем каталоге. "
                    "Параметры сохранены; вернитесь в совместимый режим "
                    "или явно выберите другую операцию."
                ),
                capability_ready=False,
                capability_issue_codes=("sequence_provider_unavailable_in_program_mode",),
                default_execution_supported=False,
                default_execution_issue_codes=("sequence_provider_unavailable_in_program_mode",),
            )

    def _refresh_active_input(self) -> None:
        self._active_input = None
        if self._context is None:
            return
        method = self.selected_method
        if method is None:
            return
        policy = (
            method.input_policy
            or default_sequence_input_policy(method.input_pattern)
        )
        self._active_input = resolve_sequence_active_input(
            self._context,
            policy,
        )

    def _presentation_input_ref(
        self,
        *,
        anchor_frame: int | None = None,
    ):
        if self._context is None:
            return None
        selected_run = next(
            (
                item
                for item in self._all_runs
                if item.run_id == self._selected_run_id
            ),
            None,
        )
        provider_id = (
            selected_run.processor_id
            if selected_run is not None
            else self._selected_provider_id
        )
        method = next(
            (
                item
                for item in self._all_methods
                if item.provider_id == provider_id
            ),
            None,
        )
        if method is None:
            return None
        policy = (
            method.input_policy
            or default_sequence_input_policy(method.input_pattern)
        )
        active_input = resolve_sequence_active_input(
            self._context,
            policy,
            anchor_frame=anchor_frame,
        )
        return active_input.input_ref if active_input is not None else None

    def _is_playhead_only_refresh(self, context: SequenceContext) -> bool:
        previous = self._context
        if previous is None or previous.scope is None or context.scope is None:
            return False
        return bool(
            previous.project_ref == context.project_ref
            and previous.project_revision == context.project_revision
            and previous.timeline_id == context.timeline_id
            and previous.timeline_revision == context.timeline_revision
            and previous.source_frame_count == context.source_frame_count
            and previous.source_snapshot_ref == context.source_snapshot_ref
            and previous.scope.start_frame == context.scope.start_frame
            and previous.scope.end_frame == context.scope.end_frame
            and previous.scope.anchor_frame != context.scope.anchor_frame
        )

    def _apply_authoring_projections(self) -> None:
        projected = []
        retained = self._retained_selected_method
        methods = self._all_methods if retained is None else (*self._all_methods, retained)
        for method in methods:
            state = self._authoring_states.get(method.provider_id)
            if state is None or state.method_id != method.method_id:
                projected.append(method)
                continue
            projected.append(
                replace(
                    method,
                    authoring_revision=state.authoring_revision,
                    parameter_revision=state.parameter_revision,
                    authoring_context_digest=state.context_digest,
                    recipe_digest=state.recipe_digest,
                    compiled_plan_digest=state.compiled_plan_digest,
                    capability_ready=state.ready,
                    capability_issue_codes=state.issue_codes,
                )
            )
        if retained is not None:
            self._retained_selected_method = replace(
                projected.pop(),
                capability_ready=False,
                capability_issue_codes=("sequence_provider_unavailable_in_program_mode",),
            )
        self._all_methods = tuple(projected)

    def _profile_runs(self) -> tuple[SequenceRunRow, ...]:
        provider_ids = {item.provider_id for item in self._profile_methods()}
        return tuple(
            item for item in self._all_runs if item.processor_id in provider_ids
        )

    def _normalize_selection(self) -> None:
        methods = self._profile_methods()
        provider_ids = {item.provider_id for item in methods}
        if self._selected_provider_id not in provider_ids:
            preferred = next(
                (
                    item
                    for item in methods
                    if item.method_id == "estimate_optical_flow" and item.available
                ),
                None,
            )
            available = next((item for item in methods if item.available), None)
            selected = preferred or available or (methods[0] if methods else None)
            self._selected_provider_id = selected.provider_id if selected else ""

        run_ids = {item.run_id for item in self._profile_runs()}
        if self._selected_run_id not in run_ids:
            runs = self._profile_runs()
            self._selected_run_id = runs[0].run_id if runs else ""

    def _load_selected_run_detail(self) -> None:
        self._selected_run_detail = None
        self._tracks = ()
        self._tracking_candidates = None
        self._tracking_quality = None
        self._result_inventory = None
        self._presentation = None
        self._presentation_viewport = None
        self._comparison = None
        self._sample_comparison = None
        if not self._selected_run_id or self._context is None:
            return
        getter = getattr(self._run_query, "get_context_run_detail", None)
        if callable(getter):
            try:
                self._selected_run_detail = getter(
                    self._context,
                    self._selected_run_id,
                )
            except Exception as exc:
                self._messages = (
                    *self._messages,
                    translate(
                        "CVMessages",
                        "Run {selected_run_id}: детали недоступны ({exc}).",
                    ).format(selected_run_id=self._selected_run_id, exc=exc),
                )
        inventory_getter = getattr(
            self._run_query,
            "get_context_result_inventory",
            None,
        )
        if callable(inventory_getter):
            try:
                self._result_inventory = inventory_getter(
                    self._context,
                    self._selected_run_id,
                    limit=100,
                )
            except Exception as exc:
                self._messages = (
                    *self._messages,
                    translate(
                        "CVMessages",
                        "Run {selected_run_id}: result catalog недоступен ({exc}).",
                    ).format(selected_run_id=self._selected_run_id, exc=exc),
                )
        self._refresh_comparison()
        self._load_tracking_projections()

    def _load_tracking_projections(self) -> None:
        if self._selected_profile_id != GENERAL_TRACKING_PROFILE_ID:
            return
        candidate_projector = getattr(
            self._tracking_candidate_adapter,
            "project",
            None,
        )
        if callable(candidate_projector):
            try:
                projection = candidate_projector(
                    self._context,
                    self._selected_run_id,
                )
                from screen_selector.cv.tracking.candidates import (
                    TrackingCandidateProjection,
                )

                if not isinstance(projection, TrackingCandidateProjection):
                    raise TypeError(
                        "Tracking candidate adapter returned an invalid "
                        "projection."
                    )
                self._tracking_candidates = projection
                self._tracks = tuple(
                    item.track for item in projection.rows
                )
            except Exception as exc:
                from screen_selector.cv.tracking.candidates import (
                    TrackingCandidateProjection,
                )

                self._tracking_candidates = TrackingCandidateProjection(
                    run_id=self._selected_run_id,
                    status=SequencePresentationStatus.FAILED,
                    issue_codes=(
                        "sequence_tracking_candidate_projection_failed",
                    ),
                    message=f"Tracking candidate projection failed ({exc}).",
                )
                self._tracks = ()
                self._messages = (
                    *self._messages,
                    (
                        translate(
                            "CVMessages",
                            "Run {selected_run_id}: tracking candidate projection "
                            "недоступна ({exc}).",
                        ).format(selected_run_id=self._selected_run_id, exc=exc)
                    ),
                )
            quality_projector = getattr(
                self._tracking_quality_adapter,
                "project",
                None,
            )
            if callable(quality_projector):
                try:
                    quality = quality_projector(
                        self._tracking_candidates,
                        context=self._context,
                    )
                    from screen_selector.cv.tracking.quality import (
                        TrackingQualityProjection,
                    )

                    if not isinstance(quality, TrackingQualityProjection):
                        raise TypeError(
                            "Tracking quality adapter returned an invalid "
                            "projection."
                        )
                    self._tracking_quality = quality
                except Exception as exc:
                    from screen_selector.cv.tracking.quality import (
                        TrackingQualityProjection,
                    )

                    self._tracking_quality = TrackingQualityProjection(
                        run_id=self._selected_run_id,
                        status=SequencePresentationStatus.FAILED,
                        issue_codes=(
                            "sequence_tracking_quality_projection_failed",
                        ),
                        message=(
                            f"Tracking quality projection failed ({exc})."
                        ),
                    )
                    self._messages = (
                        *self._messages,
                        (
                            translate(
                                "CVMessages",
                                "Run {selected_run_id}: tracking quality projection "
                                "недоступна ({exc}).",
                            ).format(selected_run_id=self._selected_run_id, exc=exc)
                        ),
                    )
            return
        track_getter = getattr(
            self._run_query,
            "get_context_track_inventory",
            None,
        )
        if not callable(track_getter):
            return
        try:
            self._tracks = track_getter(
                self._context,
                self._selected_run_id,
            )
        except Exception as exc:
            self._messages = (
                *self._messages,
                translate(
                    "CVMessages",
                    "Run {selected_run_id}: track index недоступен ({exc}).",
                ).format(selected_run_id=self._selected_run_id, exc=exc),
            )

    def _validate_baseline_context(self) -> None:
        if (
            self._baseline_ref is not None
            and self._context is not None
            and not self._baseline_ref.matches_context(self._context)
        ):
            self._baseline_ref = None
            self._comparison = None
            self._sample_comparison = None

    def _refresh_comparison(self) -> None:
        self._comparison = None
        self._sample_comparison = None
        if (
            self._experiment_adapter is None
            or self._context is None
            or self._baseline_ref is None
            or not self._selected_run_id
        ):
            return
        try:
            self._comparison = self._experiment_adapter.compare_runs(
                self._context,
                self._baseline_ref,
                self._selected_run_id,
                limit=200,
            )
        except Exception as exc:
            self._messages = (
                *self._messages,
                translate("CVMessages", "Run compare недоступен ({exc}).").format(exc=exc),
            )

    def _refresh_experiment_library(self) -> None:
        self._experiment_library = None
        self._qualification_records = ()
        if self._experiment_persistence is None or self._context is None:
            return
        try:
            self._experiment_library = self._experiment_persistence.load(
                self._context
            )
        except Exception as exc:
            self._experiment_library = SequenceExperimentLibrarySnapshot(
                status=SequencePresentationStatus.FAILED,
                issue_codes=("sequence_experiment_library_load_failed",),
                message=translate(
                    "CVMessages",
                    "Experiment manifest недоступен ({exc}).",
                ).format(exc=exc),
            )
        self._refresh_qualification_records()

    def _refresh_qualification_records(self) -> None:
        library = self._experiment_library
        if library is None:
            self._qualification_records = ()
            return
        projections: list[SequenceQualificationRecordProjection] = []
        for manifest in library.experiments:
            record_ref = str(manifest.qualification_record_ref or "").strip()
            if not record_ref:
                continue
            if self._qualification_adapter is None:
                projections.append(
                    SequenceQualificationRecordProjection(
                        experiment_id=manifest.experiment_id,
                        record_ref=record_ref,
                        status=SequencePresentationStatus.UNAVAILABLE,
                        issue_codes=(
                            "sequence_qualification_reader_unavailable",
                        ),
                        message=(
                            "Qualification record reader is not connected."
                        ),
                    )
                )
                continue
            try:
                projection = self._qualification_adapter.project(manifest)
            except Exception as exc:
                projections.append(
                    SequenceQualificationRecordProjection(
                        experiment_id=manifest.experiment_id,
                        record_ref=record_ref,
                        status=SequencePresentationStatus.FAILED,
                        issue_codes=(
                            "sequence_qualification_projection_failed",
                        ),
                        message=f"Qualification projection failed ({exc}).",
                    )
                )
                continue
            if not isinstance(
                projection,
                SequenceQualificationRecordProjection,
            ):
                projections.append(
                    SequenceQualificationRecordProjection(
                        experiment_id=manifest.experiment_id,
                        record_ref=record_ref,
                        status=SequencePresentationStatus.FAILED,
                        issue_codes=(
                            "sequence_qualification_projection_invalid",
                        ),
                        message=(
                            "Qualification adapter returned an invalid "
                            "projection."
                        ),
                    )
                )
                continue
            projections.append(projection)
        self._qualification_records = tuple(projections)

    def load_more_result_inventory(
        self,
        section: str,
        *,
        limit: int = 100,
    ) -> SequenceWorkspaceSnapshot:
        if self._context is None or not self._selected_run_id:
            return self.snapshot()
        inventory = self._result_inventory
        if inventory is None:
            return self.snapshot()
        getter_name = {
            "outputs": "get_context_output_channel_page",
            "entities": "get_context_entity_page",
            "issues": "get_context_issue_page",
        }.get(str(section))
        if not getter_name:
            raise ValueError(
                f"Unsupported result inventory section: {section!r}."
            )
        getter = getattr(self._run_query, getter_name, None)
        if not callable(getter):
            return self.snapshot()
        cursor = {
            "outputs": inventory.output_next_cursor,
            "entities": inventory.entity_next_cursor,
            "issues": inventory.issue_next_cursor,
        }[section]
        if not cursor:
            return self.snapshot()
        page_kwargs = {}
        if section == "issues" and inventory.issue_severity:
            page_kwargs["severity"] = inventory.issue_severity
        page = getter(
            self._context,
            self._selected_run_id,
            cursor=cursor,
            limit=limit,
            **page_kwargs,
        )
        if section == "outputs":
            updated = replace(
                inventory,
                output_channels=(
                    *inventory.output_channels,
                    *page.items,
                ),
                output_next_cursor=page.next_cursor,
                output_total_count=page.total_count,
            )
        elif section == "entities":
            updated = replace(
                inventory,
                entities=(*inventory.entities, *page.items),
                entity_next_cursor=page.next_cursor,
                entity_total_count=page.total_count,
            )
        else:
            updated = replace(
                inventory,
                issues=(*inventory.issues, *page.items),
                issue_next_cursor=page.next_cursor,
                issue_total_count=page.total_count,
            )
        self._result_inventory = updated
        return self.snapshot()

    def reload_result_inventory(
        self,
        *,
        issue_severity: str = "",
        limit: int = 100,
    ) -> SequenceWorkspaceSnapshot:
        if self._context is None or not self._selected_run_id:
            return self.snapshot()
        getter = getattr(
            self._run_query,
            "get_context_result_inventory",
            None,
        )
        if not callable(getter):
            return self.snapshot()
        try:
            normalized_severity = str(issue_severity or "").strip().lower()
            getter_kwargs = {"limit": limit}
            if normalized_severity:
                getter_kwargs["issue_severity"] = normalized_severity
            self._result_inventory = getter(
                self._context,
                self._selected_run_id,
                **getter_kwargs,
            )
        except Exception as exc:
            self._messages = (
                *self._messages,
                translate(
                    "CVMessages",
                    "Run {selected_run_id}: result catalog filter недоступен ({exc}).",
                ).format(selected_run_id=self._selected_run_id, exc=exc),
            )
        return self.snapshot()

    def _maybe_load_selected_presentation(self) -> None:
        if self._defer_presentation_queries:
            return
        if not self._selected_run_id or self._context is None:
            return
        try:
            self._presentation = self.load_presentation(
                self._context,
                self._selected_run_id,
            )
            request = self.sample_comparison_request()
            if request is not None:
                baseline_ref, comparison, selection = request
                self._sample_comparison = self.load_sample_comparison(
                    self._context,
                    self._selected_run_id,
                    self._presentation,
                    baseline_ref=baseline_ref,
                    run_comparison=comparison,
                    selection=selection,
                )
            self._log_presentation_summary()
        except Exception as exc:
            # Presentation failures are represented by its typed status when
            # the adapter supports it; metadata selection must remain usable.
            error_signature = (
                self._selected_run_id,
                type(exc).__name__,
                str(exc)[:256],
            )
            if error_signature != self._last_presentation_error_signature:
                self._last_presentation_error_signature = error_signature
                sequence_logger.error(
                    "Sequence presentation query failed: run_id=%s "
                    "error_type=%s error=%s",
                    self._selected_run_id,
                    type(exc).__name__,
                    str(exc).replace("\n", " ")[:512],
                )
            self._presentation = None
            self._sample_comparison = None

    def _log_presentation_summary(self) -> None:
        presentation = self._presentation
        if presentation is None:
            return
        output = presentation.output_presentation
        signature = (
            presentation.run_id,
            presentation.run_status,
            presentation.status.value,
            output.status.value if output is not None else "unavailable",
            output.output_kind if output is not None else "",
        )
        if signature == self._last_presentation_log_signature:
            return
        self._last_presentation_log_signature = signature
        observation_count = sum(
            len(sample.observations) for sample in presentation.active_samples
        )
        issue_count = sum(
            len(sample.issue_codes) for sample in presentation.active_samples
        ) + sum(
            len(point.issue_codes) for point in presentation.timeline_points
        )
        sequence_logger.info(
            "Sequence bounded projection resolved: run_id=%s run_status=%s "
            "viewport=%s-%s active_samples=%s timeline_points=%s "
            "observations=%s issues=%s",
            presentation.run_id,
            presentation.run_status or "unavailable",
            presentation.viewport_start,
            presentation.viewport_end,
            len(presentation.active_samples),
            len(presentation.timeline_points),
            observation_count,
            issue_count,
        )
        sequence_logger.info(
            "Sequence presentation resolved: run_id=%s status=%s "
            "output_status=%s output_kind=%s view=%s rows=%s series=%s "
            "trajectory_points=%s message=%s",
            presentation.run_id,
            presentation.status.value,
            output.status.value if output is not None else "unavailable",
            output.output_kind if output is not None else "unavailable",
            output.view_kind.value if output is not None else "unavailable",
            len(output.rows) if output is not None else 0,
            len(output.series) if output is not None else 0,
            len(output.trajectory_points) if output is not None else 0,
            presentation.message.replace("\n", " ")[:512],
        )

    def _set_presentation_status(
        self,
        *,
        context_digest: str,
        run_id: str,
        status: SequencePresentationStatus,
        message: str,
        viewport: tuple[int, int] | None = None,
    ) -> SequenceWorkspaceSnapshot:
        if self._context is None:
            raise RuntimeError("Sequence workspace has not been refreshed.")
        if (
            context_digest != self._context.digest
            or run_id != self._selected_run_id
        ):
            raise RuntimeError(
                "Sequence presentation belongs to a stale context or run."
            )
        scope = self._context.scope
        start = scope.start_frame if scope is not None else 0
        end = scope.end_frame if scope is not None else 0
        if scope is not None and viewport is not None:
            start = max(scope.start_frame, int(viewport[0]))
            end = min(scope.end_frame, int(viewport[1]))
            if end < start:
                raise ValueError(
                    "Presentation viewport is outside the Sequence scope."
                )
        anchor = scope.anchor_frame if scope is not None else 0
        self._presentation = SequenceResultPresentation(
            context_digest=context_digest,
            run_id=run_id,
            status=status,
            viewport_start=start,
            viewport_end=end,
            anchor_frame=anchor,
            message=message,
        )
        self._sample_comparison = None
        return self.snapshot()


def _is_sha256(value: object) -> bool:
    normalized = str(value or "").strip().lower()
    return bool(
        len(normalized) == 64
        and all(
            character in "0123456789abcdef"
            for character in normalized
        )
    )
