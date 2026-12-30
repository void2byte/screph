"""Project-scoped guard over the existing temporal run query service."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Mapping

from .contracts import TemporalProjectBinding


class TemporalProjectScopeError(LookupError):
    pass


class ProjectBoundTemporalRunQueryService:
    """Fail-closed decorator for every run-id based temporal query."""

    def __init__(
        self,
        query_service,
        project_binding: Callable[[], TemporalProjectBinding],
        *,
        allow_unbound_legacy: bool = False,
    ) -> None:
        self._query_service = query_service
        self._project_binding = project_binding
        self._allow_unbound_legacy = bool(allow_unbound_legacy)

    def _current_binding(self) -> TemporalProjectBinding:
        binding = self._project_binding()
        if not isinstance(binding, TemporalProjectBinding):
            raise TypeError(
                "project_binding provider must return TemporalProjectBinding."
            )
        return binding

    def immutable_experiment_reader(self, authority):
        """Open only owner-authorized historical refs without relaxing live guards."""
        from .immutable_read import ImmutableTemporalRunQuery

        return ImmutableTemporalRunQuery(self._query_service, self._current_binding, authority)

    def _assert_project(self, run_id: str, *, binding_only: bool = False) -> Mapping[str, Any]:
        snapshot = (
            self._query_service.get_run_input_binding(run_id)
            if binding_only else self._query_service.get_run_input_snapshot(run_id)
        )
        stored_ref = str(snapshot.get("project_ref") or "").strip()
        current_binding = self._current_binding()
        current_ref = current_binding.project_ref
        if not stored_ref:
            if self._allow_unbound_legacy:
                return snapshot
            raise TemporalProjectScopeError(
                f"Temporal run {run_id!r} has no project binding."
            )
        if stored_ref != current_ref:
            raise TemporalProjectScopeError(
                f"Temporal run {run_id!r} belongs to another project."
            )
        stored_generation = snapshot.get("project_generation")
        if (
            stored_generation is not None
            and int(stored_generation) != current_binding.project_generation
        ):
            raise TemporalProjectScopeError(
                f"Temporal run {run_id!r} belongs to another project revision."
            )
        return snapshot

    def list_runs(self):
        visible = []
        for record in self._query_service.list_runs():
            try:
                self._assert_project(str(record.run_id))
            except TemporalProjectScopeError:
                continue
            visible.append(record)
        return tuple(visible)

    def get_run(self, run_id: str):
        self._assert_project(run_id)
        return self._query_service.get_run(run_id)

    def get_run_config(self, run_id: str):
        self._assert_project(run_id)
        return self._query_service.get_run_config(run_id)

    def get_run_provenance(self, run_id: str):
        self._assert_project(run_id)
        return self._query_service.get_run_provenance(run_id)

    def get_run_input_snapshot(self, run_id: str):
        return self._assert_project(run_id)

    def query_frame(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id, binding_only=True)
        return self._query_service.query_frame(run_id, *args, **kwargs)

    def query_frame_state(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id, binding_only=True)
        return self._query_service.query_frame_state(run_id, *args, **kwargs)

    def query_track_boxes(self, run_id: str):
        self._assert_project(run_id, binding_only=True)
        return self._query_service.query_track_boxes(run_id)

    def evaluate_freshness(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id)
        return self._query_service.evaluate_freshness(run_id, *args, **kwargs)

    def query_run_observations(self, run_id: str):
        self._assert_project(run_id)
        return self._query_service.query_run_observations(run_id)

    def query_track_inventory(self, run_id: str):
        self._assert_project(run_id)
        return self._query_service.query_track_inventory(run_id)

    def validate_terminal_commit(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id)
        return self._query_service.validate_terminal_commit(
            run_id,
            *args,
            **kwargs,
        )

    def build_runtime_evidence_ref(self, run_id: str):
        """Return an exact owner ref only after current project validation."""

        self._assert_project(run_id)
        root = getattr(self._query_service, "root", None)
        if root is None:
            raise RuntimeError("Temporal Result Store root is unavailable")
        from screen_selector.cv.result_store.runtime_evidence_adapter import (
            build_temporal_run_evidence_ref,
        )

        return build_temporal_run_evidence_ref(root, run_id)

    def query_output_channel_page(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id)
        return self._query_service.query_output_channel_page(
            run_id,
            *args,
            **kwargs,
        )

    def query_entity_inventory_page(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id)
        return self._query_service.query_entity_inventory_page(
            run_id,
            *args,
            **kwargs,
        )

    def query_issue_inventory_page(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id)
        return self._query_service.query_issue_inventory_page(
            run_id,
            *args,
            **kwargs,
        )

    def project_to_timeline(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id)
        return self._query_service.project_to_timeline(
            run_id,
            *args,
            **kwargs,
        )

    def reproject_to_timeline(self, run_id: str, *args, **kwargs):
        self._assert_project(run_id)
        return self._query_service.reproject_to_timeline(
            run_id,
            *args,
            **kwargs,
        )


__all__ = [
    "ProjectBoundTemporalRunQueryService",
    "TemporalProjectScopeError",
]
