"""Project application service for exact Final Code Runtime scenarios."""

from __future__ import annotations

from collections.abc import Sequence

from project_core import ArtifactStore
from runtime.inspection import ArtifactPayloadRef
from runtime.process_host import ProcessLaunchSpec
from runtime.scenarios import (
    RuntimeAssertionSpec,
    RuntimeScenarioSpec,
    require_resolved_runtime_scenario,
)
from runtime.scenarios.store import RuntimeReportStore, RuntimeScenarioStore

from .final_code_reporting import (
    FinalCodeReportPublisher,
    build_final_code_scenario,
    final_code_scenario_resolution_context,
)


class FinalCodeScenarioProjectService:
    """Author and resolve Final Code scenarios in one explicit project store."""

    def __init__(self, artifacts: ArtifactStore) -> None:
        if not isinstance(artifacts, ArtifactStore):
            raise TypeError("artifacts must be an ArtifactStore")
        self._scenario_store = RuntimeScenarioStore(artifacts)
        self._report_store = RuntimeReportStore(artifacts)

    def author(
        self,
        *,
        scenario_id: str,
        project_id: str,
        project_revision: str,
        launch_spec: ProcessLaunchSpec,
        assertions: Sequence[RuntimeAssertionSpec],
    ) -> ArtifactPayloadRef:
        scenario = build_final_code_scenario(
            scenario_id=scenario_id,
            project_id=project_id,
            project_revision=project_revision,
            launch_spec=launch_spec,
            assertions=assertions,
        )
        return self._scenario_store.publish(scenario)

    def list_refs(
        self,
        *,
        project_id: str | None = None,
        project_revision: str | None = None,
    ) -> tuple[ArtifactPayloadRef, ...]:
        refs = tuple(
            ref
            for ref in self._scenario_store.list_refs()
            if ref.metadata.get("target_id") == "screph.codegen.final_code"
        )
        if project_id is not None:
            normalized_project = str(project_id).strip()
            refs = tuple(
                ref
                for ref in refs
                if ref.metadata.get("project_id") == normalized_project
            )
        if project_revision is not None:
            normalized_revision = str(project_revision).strip()
            refs = tuple(
                ref
                for ref in refs
                if ref.metadata.get("project_revision") == normalized_revision
            )
        return refs

    def load(self, scenario_ref: ArtifactPayloadRef) -> RuntimeScenarioSpec:
        return self._scenario_store.load(scenario_ref)

    def ref_for_scenario_id(self, scenario_id: str) -> ArtifactPayloadRef:
        normalized = str(scenario_id or "").strip()
        if not normalized:
            raise ValueError("scenario_id must be a non-empty string")
        matches = tuple(
            ref
            for ref in self.list_refs()
            if ref.metadata.get("scenario_id") == normalized
        )
        if len(matches) != 1:
            raise LookupError(
                f"exact Final Code scenario is unavailable: {normalized}"
            )
        return matches[0]

    def preview_publisher(self) -> FinalCodeReportPublisher:
        return FinalCodeReportPublisher(self._report_store)

    def require_resolved(
        self,
        scenario_ref: ArtifactPayloadRef,
        *,
        launch_spec: ProcessLaunchSpec,
        project_id: str,
        project_revision: str,
    ) -> RuntimeScenarioSpec:
        scenario = self._scenario_store.load(scenario_ref)
        return require_resolved_runtime_scenario(
            scenario,
            final_code_scenario_resolution_context(
                launch_spec=launch_spec,
                project_id=project_id,
                project_revision=project_revision,
            ),
        )

    def publisher_for(
        self,
        scenario_ref: ArtifactPayloadRef,
        *,
        launch_spec: ProcessLaunchSpec,
        project_id: str,
        project_revision: str,
    ) -> FinalCodeReportPublisher:
        scenario = self.require_resolved(
            scenario_ref,
            launch_spec=launch_spec,
            project_id=project_id,
            project_revision=project_revision,
        )
        return FinalCodeReportPublisher(
            self._report_store,
            scenario_id=scenario.scenario_id,
            assertions=scenario.assertions,
        )


__all__ = ["FinalCodeScenarioProjectService"]
