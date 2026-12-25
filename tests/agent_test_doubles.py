from __future__ import annotations

from dataclasses import replace
from typing import Any


class NoopAgentHistoryStore:
    """In-memory action sink for tests that do not exercise persistence."""

    def __init__(self) -> None:
        self.actions: list[dict[str, Any]] = []

    def append_action(self, *, phase: str, request: Any, result: Any) -> None:
        self.actions.append(
            {
                "phase": str(phase or ""),
                "request": request,
                "result": result,
            }
        )


class GuardedGraphEditorTestMixin:
    """Minimal guarded graph authority used by assistant mutation doubles."""

    def get_graph_authority_generation(self) -> int:
        return int(getattr(self, "_graph_authority_generation", 0))

    def apply_graph_spec_transition(
        self,
        spec,
        *,
        expected_spec_id,
        expected_revision,
        expected_semantic_digest,
        mutation_operation="",
        mutation_identity_policy="preserve",
        expected_authority_generation=None,
    ) -> None:
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            advance_graph_spec_revision,
            graph_spec_semantic_digest,
        )

        current = self._graph_spec
        expected = (
            expected_revision.to_dict()
            if hasattr(expected_revision, "to_dict")
            else dict(expected_revision)
        )
        if str(current.spec_id) != str(expected_spec_id):
            raise RuntimeError("identity changed")
        if current.revision.to_dict() != expected:
            raise RuntimeError("revision changed")
        if graph_spec_semantic_digest(current) != expected_semantic_digest:
            raise RuntimeError("digest changed")
        generation = self.get_graph_authority_generation()
        if (
            expected_authority_generation is not None
            and generation != int(expected_authority_generation)
        ):
            raise RuntimeError("authority generation changed")
        identity_changed = str(current.spec_id) != str(spec.spec_id)
        if mutation_identity_policy == "replace" and not identity_changed:
            raise RuntimeError("identity replacement required")
        if mutation_identity_policy == "preserve" and identity_changed:
            raise RuntimeError("identity preservation required")
        if not identity_changed:
            advance_graph_spec_revision(current, spec)
        self._graph_spec = spec
        self._graph_authority_generation = generation + 1
        operations = getattr(self, "mutation_operations", None)
        if isinstance(operations, list):
            operations.append(str(mutation_operation or ""))


class GuardedPipelineEditorTestMixin:
    """Minimal guarded linear-pipeline authority for assistant tests."""

    def get_pipeline_authority_generation(self) -> int:
        return int(getattr(self, "_pipeline_authority_generation", 0))

    def apply_spec_transition(
        self,
        spec,
        *,
        expected_spec_id,
        expected_revision,
        expected_semantic_digest,
        silent=False,
        mutation_operation="",
        mutation_identity_policy="preserve",
        expected_authority_generation=None,
    ) -> None:
        from screen_selector.cv.pipeline.models import (
            advance_pipeline_spec_revision,
            canonicalize_pipeline_spec,
            pipeline_spec_semantic_digest,
        )

        current = self._spec
        canonical_current = canonicalize_pipeline_spec(current)
        expected = (
            expected_revision.to_dict()
            if hasattr(expected_revision, "to_dict")
            else dict(expected_revision)
        )
        if str(current.spec_id) != str(expected_spec_id):
            raise RuntimeError("identity changed")
        if current.revision.to_dict() != expected:
            raise RuntimeError("revision changed")
        if (
            pipeline_spec_semantic_digest(canonical_current)
            != expected_semantic_digest
        ):
            raise RuntimeError("digest changed")
        generation = self.get_pipeline_authority_generation()
        if (
            expected_authority_generation is not None
            and generation != int(expected_authority_generation)
        ):
            raise RuntimeError("authority generation changed")
        identity_changed = str(current.spec_id) != str(spec.spec_id)
        if mutation_identity_policy == "replace" and not identity_changed:
            raise RuntimeError("identity replacement required")
        if mutation_identity_policy == "preserve" and identity_changed:
            raise RuntimeError("identity preservation required")
        if not identity_changed:
            advance_pipeline_spec_revision(canonical_current, spec)
        self._spec = spec
        self._pipeline_authority_generation = generation + 1
        operations = getattr(self, "pipeline_mutation_operations", None)
        if isinstance(operations, list):
            operations.append(str(mutation_operation or ""))


def apply_previewed_action(runtime: Any, request: Any) -> Any:
    """Exercise the production preview-token handshake in mutation tests."""

    preview = runtime.preview_action(
        replace(request, confirmed=False, preview_token="")
    )
    assert preview.preview_token
    return runtime.apply_action(
        replace(
            request,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
