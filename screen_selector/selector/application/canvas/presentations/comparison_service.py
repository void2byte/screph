"""Typed application launcher for in-canvas comparison sessions."""

from __future__ import annotations

from collections.abc import Mapping
import logging

from screen_selector.selector.application.canvas.workspace.transaction import (
    CanvasWorkspaceMutationRejected,
    CanvasWorkspaceRollbackError,
    CanvasWorkspaceTransaction,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationSpec,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssue,
    CanvasIssueCategory,
    CanvasIssueCode,
    CanvasOperationFailure,
    CanvasOperationResult,
)
from screen_selector.selector.domain.canvas_workspace_layout import (
    CanvasWorkspaceLayoutPolicy,
)

logger = logging.getLogger(__name__)


class CanvasComparisonService:
    supports_atomic_artifact_materials = True

    def __init__(
        self,
        *,
        workspace,
        presentation_controller,
        active_binding=None,
        evidence_widget=None,
    ) -> None:
        self._workspace = workspace
        self._controller = presentation_controller
        self._active_binding = active_binding
        self._evidence_widget = evidence_widget

    def assign_comparison_panes(self, assignments, *, artifact_materials=None):
        """Assign explicit existing panes atomically; preserve layout and others."""
        if not isinstance(assignments, Mapping) or not assignments:
            raise ValueError("Explicit pane assignments are required.")
        specs = []
        ids = {}
        for pane_id, value in assignments.items():
            if self._workspace.pane(str(pane_id)) is None:
                raise ValueError(f"Canvas pane is unavailable: {pane_id}")
            if isinstance(value, CanvasPresentationSpec):
                existing = self._controller.spec(value.presentation_id)
                if (
                    existing is not None
                    and existing.descriptor_hash != value.descriptor_hash
                ):
                    raise ValueError(
                        "A comparison presentation identity has different content."
                    )
                if existing is None:
                    specs.append(value)
                ids[str(pane_id)] = value.presentation_id
            elif isinstance(value, str) and self._controller.spec(value) is not None:
                ids[str(pane_id)] = value
            else:
                raise ValueError(
                    "Comparison pane requires a presentation descriptor or registered id."
                )
        materials = self._normalize_artifact_materials(artifact_materials)
        with CanvasWorkspaceTransaction(
            workspace=self._workspace,
            presentation_controller=self._controller,
            operation="assign_comparison_panes",
        ) as transaction:
            for artifact_ref, material in materials:
                transaction.register_artifact_material(
                    artifact_ref, material, owner="canvas.comparison"
                )
            for spec in specs:
                transaction.register(spec)
            for pane_id, presentation_id in ids.items():
                transaction.assign(pane_id, presentation_id)
            transaction.commit()
        return ids

    def _commit_canvas_comparison(
        self,
        presentations=(),
        layout="split_vertical",
        active_pane_id="",
        evidence_plugin_id="",
        artifact_materials=None,
        registry_presentations=(),
        replace_existing=False,
    ) -> tuple[str, ...]:
        """Open descriptors/ids in the central workspace; pixel payloads are rejected."""
        normalized_layout = str(layout or "").strip().lower()
        capacity = CanvasWorkspaceLayoutPolicy.capacity(normalized_layout)
        if capacity is None:
            raise ValueError(f"Unsupported canvas comparison layout: {layout!r}")

        values = tuple(presentations or ())
        if len(values) > capacity:
            raise ValueError(
                f"Canvas comparison layout {normalized_layout!r} has "
                f"{capacity} panes, but {len(values)} presentations were requested."
            )

        material_items = self._normalize_artifact_materials(artifact_materials)
        ids: list[str] = []
        specs_to_register: list[CanvasPresentationSpec] = []
        specs_to_update: list[CanvasPresentationSpec] = []
        pending_ids: set[str] = set()
        pending_specs: dict[str, CanvasPresentationSpec] = {}

        def queue_spec(spec: CanvasPresentationSpec) -> None:
            presentation_id = spec.presentation_id
            pending = pending_specs.get(presentation_id)
            if pending is not None:
                if pending.descriptor_hash != spec.descriptor_hash:
                    raise ValueError(
                        "Canvas comparison contains conflicting descriptors "
                        f"for {presentation_id!r}."
                    )
                return
            pending_specs[presentation_id] = spec
            existing = self._controller.spec(presentation_id)
            if existing is None:
                specs_to_register.append(spec)
                pending_ids.add(presentation_id)
            elif existing.descriptor_hash != spec.descriptor_hash:
                if not replace_existing:
                    raise ValueError(
                        "Canvas presentation already has a different "
                        f"descriptor: {presentation_id!r}."
                    )
                specs_to_update.append(spec)

        for value in values:
            if isinstance(value, dict):
                value = CanvasPresentationSpec.from_dict(value)
            if isinstance(value, CanvasPresentationSpec):
                presentation_id = value.presentation_id
                ids.append(presentation_id)
                queue_spec(value)
            elif isinstance(value, str):
                if self._controller.spec(value) is None and value not in pending_ids:
                    raise KeyError(f"Unknown presentation: {value}")
                ids.append(value)
            else:
                raise TypeError(
                    "Canvas comparison accepts presentation descriptors or ids, never pixels"
                )
        for value in tuple(registry_presentations or ()):
            if isinstance(value, dict):
                value = CanvasPresentationSpec.from_dict(value)
            if not isinstance(value, CanvasPresentationSpec):
                raise TypeError(
                    "Canvas comparison registry accepts presentation descriptors only"
                )
            queue_spec(value)

        target = str(active_pane_id or "").strip()
        with CanvasWorkspaceTransaction(
            workspace=self._workspace,
            presentation_controller=self._controller,
            operation="open_canvas_comparison",
        ) as transaction:
            for artifact_ref, material in material_items:
                transaction.register_artifact_material(
                    artifact_ref,
                    material,
                    owner="canvas.comparison",
                )
            transaction.set_layout(normalized_layout)

            for spec in specs_to_register:
                transaction.register(spec)
            for spec in specs_to_update:
                transaction.update(spec)

            panes = self._workspace.panes()
            source_id = str(
                getattr(self._controller, "SOURCE_PRESENTATION_ID", "source")
                or "source"
            )
            for index, pane in enumerate(panes):
                presentation_id = ids[index] if index < len(ids) else source_id
                transaction.assign(pane.pane_id, presentation_id)
            if target:
                transaction.activate(target)
            transaction.commit()
        if self._evidence_widget is not None:
            parent = self._evidence_widget.parentWidget()
            while parent is not None:
                show_compare = getattr(parent, "show_compare_evidence", None)
                if callable(show_compare):
                    show_compare()
                    break
                parent = parent.parentWidget()
        logger.info(
            "Canvas comparison opened: layout=%s presentations=%s active_pane=%s "
            "evidence_plugin=%s",
            normalized_layout,
            tuple(ids),
            target or str(getattr(self._workspace.active_pane(), "pane_id", "")),
            str(evidence_plugin_id or ""),
        )
        return tuple(ids)

    def open_canvas_comparison(
        self,
        presentations=(),
        layout="split_vertical",
        active_pane_id="",
        evidence_plugin_id="",
        artifact_materials=None,
        registry_presentations=(),
        replace_existing=False,
    ) -> CanvasOperationResult[tuple[str, ...]]:
        """Result-based public command for expected comparison rejections."""

        context = self._diagnostic_context(
            "open_canvas_comparison",
            layout=str(layout or ""),
            pane_id=str(active_pane_id or ""),
            evidence_plugin_id=str(evidence_plugin_id or ""),
        )
        values = tuple(presentations or ())
        registry_values = tuple(registry_presentations or ())
        validation_issue = self._validate_request(
            values,
            layout=layout,
            active_pane_id=active_pane_id,
            context=context,
            artifact_materials=artifact_materials,
            registry_presentations=registry_values,
            replace_existing=bool(replace_existing),
        )
        if validation_issue is not None:
            logger.warning(
                "Canvas comparison rejected: code=%s context=%s",
                validation_issue.code,
                dict(validation_issue.context),
            )
            return CanvasOperationResult.failure(validation_issue)
        try:
            opened = self._commit_canvas_comparison(
                values,
                layout=layout,
                active_pane_id=active_pane_id,
                evidence_plugin_id=evidence_plugin_id,
                artifact_materials=artifact_materials,
                registry_presentations=registry_values,
                replace_existing=replace_existing,
            )
        except CanvasWorkspaceMutationRejected as exc:
            logger.warning(
                "Canvas comparison rejected: code=%s context=%s",
                exc.issue.code,
                dict(exc.issue.context),
            )
            return CanvasOperationResult.failure(exc.issue)
        except CanvasWorkspaceRollbackError as exc:
            issue = CanvasIssue(
                "canvas_comparison_rollback_failed",
                str(exc) or "Canvas comparison rollback was incomplete.",
                CanvasIssueCategory.INVARIANT_VIOLATION,
                context,
            )
            logger.exception(
                "Canvas comparison failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        except CanvasOperationFailure as exc:
            logger.error(
                "Canvas comparison failed: code=%s context=%s",
                exc.issue.code,
                dict(exc.issue.context),
            )
            return CanvasOperationResult.failure(exc.issue)
        except Exception as exc:
            issue = CanvasIssue(
                "canvas_comparison_commit_failed",
                str(exc) or "Canvas comparison could not be opened.",
                CanvasIssueCategory.RECOVERABLE_RUNTIME,
                context,
            )
            logger.exception(
                "Canvas comparison failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue)
        return CanvasOperationResult.success(opened)

    # The former ``try_`` name remains as a same-semantics alias during the
    # embedding migration. Both entry points return CanvasOperationResult.
    try_open_canvas_comparison = open_canvas_comparison

    def _validate_request(
        self,
        presentations,
        *,
        layout,
        active_pane_id,
        context,
        artifact_materials,
        registry_presentations,
        replace_existing,
    ) -> CanvasIssue | None:
        normalized_layout = str(layout or "").strip().lower()
        capacity = CanvasWorkspaceLayoutPolicy.capacity(normalized_layout)
        if capacity is None:
            return CanvasIssue(
                CanvasIssueCode.WORKSPACE_LAYOUT_UNSUPPORTED,
                f"Unsupported Canvas comparison layout: {layout!r}.",
                CanvasIssueCategory.USER_REJECTION,
                context,
            )
        values = tuple(presentations or ())
        if len(values) > capacity:
            return CanvasIssue(
                "canvas_comparison_capacity_exceeded",
                (
                    f"Canvas layout {normalized_layout!r} has {capacity} panes "
                    f"for {len(values)} requested presentations."
                ),
                CanvasIssueCategory.USER_REJECTION,
                {**context, "capacity": capacity, "requested": len(values)},
            )
        target = str(active_pane_id or "").strip()
        if target and self._workspace.pane(target) is None:
            # The requested layout may create the target pane. Validate against
            # the actual stable collection after filling the template, including
            # collections whose secondary ids have already been reordered.
            current_order = tuple(str(pane.pane_id) for pane in self._workspace.panes())
            try:
                allowed = CanvasWorkspaceLayoutPolicy.fill_pane_order(
                    current_order,
                    capacity,
                )
            except ValueError:
                allowed = ()
            if target not in allowed:
                return CanvasIssue(
                    CanvasIssueCode.WORKSPACE_PANE_MISSING,
                    f"Canvas comparison pane {target!r} is not in the layout.",
                    CanvasIssueCategory.USER_REJECTION,
                    context,
                )
        try:
            self._normalize_artifact_materials(artifact_materials)
        except (TypeError, ValueError) as exc:
            return CanvasIssue(
                "canvas_comparison_material_invalid",
                str(exc) or "Canvas comparison material is invalid.",
                CanvasIssueCategory.USER_REJECTION,
                context,
            )
        pending_specs: dict[str, CanvasPresentationSpec] = {}
        for index, value in enumerate(values):
            try:
                spec = (
                    CanvasPresentationSpec.from_dict(value)
                    if isinstance(value, dict)
                    else value
                )
            except (TypeError, ValueError) as exc:
                return CanvasIssue(
                    "canvas_comparison_descriptor_invalid",
                    str(exc) or "Canvas presentation descriptor is invalid.",
                    CanvasIssueCategory.USER_REJECTION,
                    {**context, "index": index},
                )
            if isinstance(spec, CanvasPresentationSpec):
                presentation_id = spec.presentation_id
                pending = pending_specs.get(presentation_id)
                if (
                    pending is not None
                    and pending.descriptor_hash != spec.descriptor_hash
                ):
                    return CanvasIssue(
                        "canvas_comparison_descriptor_conflict",
                        (
                            "Canvas comparison contains conflicting descriptors "
                            f"for {presentation_id!r}."
                        ),
                        CanvasIssueCategory.USER_REJECTION,
                        {
                            **context,
                            "presentation_id": presentation_id,
                            "index": index,
                        },
                    )
                pending_specs[presentation_id] = spec
                existing = self._controller.spec(presentation_id)
                if (
                    existing is not None
                    and existing.descriptor_hash != spec.descriptor_hash
                    and not replace_existing
                ):
                    return CanvasIssue(
                        "canvas_comparison_descriptor_conflict",
                        (
                            "Canvas presentation already has a different "
                            f"descriptor: {presentation_id!r}."
                        ),
                        CanvasIssueCategory.STALE_INPUT,
                        {
                            **context,
                            "presentation_id": presentation_id,
                            "index": index,
                        },
                    )
                continue
            if isinstance(spec, str):
                if self._controller.spec(spec) is None and spec not in pending_specs:
                    return CanvasIssue(
                        CanvasIssueCode.PRESENTATION_MISSING,
                        f"Canvas presentation {spec!r} is unavailable.",
                        CanvasIssueCategory.STALE_INPUT,
                        {**context, "presentation_id": spec, "index": index},
                    )
                continue
            return CanvasIssue(
                "canvas_comparison_payload_invalid",
                "Canvas comparison accepts descriptors or ids, never pixels.",
                CanvasIssueCategory.USER_REJECTION,
                {**context, "index": index, "type": type(value).__name__},
            )
        for index, value in enumerate(tuple(registry_presentations or ())):
            try:
                spec = (
                    CanvasPresentationSpec.from_dict(value)
                    if isinstance(value, dict)
                    else value
                )
            except (TypeError, ValueError) as exc:
                return CanvasIssue(
                    "canvas_comparison_descriptor_invalid",
                    str(exc) or "Canvas presentation descriptor is invalid.",
                    CanvasIssueCategory.USER_REJECTION,
                    {**context, "registry_index": index},
                )
            if not isinstance(spec, CanvasPresentationSpec):
                return CanvasIssue(
                    "canvas_comparison_registry_payload_invalid",
                    "Canvas comparison registry accepts descriptors only.",
                    CanvasIssueCategory.USER_REJECTION,
                    {
                        **context,
                        "registry_index": index,
                        "type": type(value).__name__,
                    },
                )
            presentation_id = spec.presentation_id
            pending = pending_specs.get(presentation_id)
            if pending is not None and pending.descriptor_hash != spec.descriptor_hash:
                return CanvasIssue(
                    "canvas_comparison_descriptor_conflict",
                    (
                        "Canvas comparison contains conflicting descriptors "
                        f"for {presentation_id!r}."
                    ),
                    CanvasIssueCategory.USER_REJECTION,
                    {
                        **context,
                        "presentation_id": presentation_id,
                        "registry_index": index,
                    },
                )
            pending_specs[presentation_id] = spec
            existing = self._controller.spec(presentation_id)
            if (
                existing is not None
                and existing.descriptor_hash != spec.descriptor_hash
                and not replace_existing
            ):
                return CanvasIssue(
                    "canvas_comparison_descriptor_conflict",
                    (
                        "Canvas presentation already has a different "
                        f"descriptor: {presentation_id!r}."
                    ),
                    CanvasIssueCategory.STALE_INPUT,
                    {
                        **context,
                        "presentation_id": presentation_id,
                        "registry_index": index,
                    },
                )
        return None

    def _diagnostic_context(
        self,
        operation: str,
        **context,
    ) -> dict[str, object]:
        active = self._workspace.active_pane()
        context_builder = getattr(self._controller, "diagnostic_context", None)
        base = (
            context_builder(operation)
            if callable(context_builder)
            else {"operation": str(operation)}
        )
        return {
            **base,
            "workspace_revision": int(
                getattr(self._workspace, "workspace_commit_revision", 0) or 0
            ),
            "active_pane_id": str(getattr(active, "pane_id", "") or ""),
            **context,
        }

    @staticmethod
    def _normalize_artifact_materials(
        artifact_materials,
    ) -> tuple[tuple[str, CanvasArtifactMaterial], ...]:
        if artifact_materials is None:
            return ()
        if isinstance(artifact_materials, Mapping):
            values = tuple(artifact_materials.items())
        else:
            try:
                values = tuple(artifact_materials)
            except TypeError as exc:
                raise TypeError(
                    "artifact_materials must be a mapping or pair sequence"
                ) from exc
        normalized: list[tuple[str, CanvasArtifactMaterial]] = []
        seen: set[str] = set()
        for item in values:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise TypeError(
                    "artifact_materials entries must be (artifact_ref, material) pairs"
                )
            artifact_ref = str(item[0] or "").strip()
            material = item[1]
            if not artifact_ref:
                raise ValueError("artifact material identity must be non-empty")
            if not isinstance(material, CanvasArtifactMaterial):
                raise TypeError(
                    "artifact_materials requires CanvasArtifactMaterial values"
                )
            if artifact_ref in seen:
                raise ValueError(
                    f"duplicate Canvas artifact material: {artifact_ref!r}"
                )
            seen.add(artifact_ref)
            normalized.append((artifact_ref, material))
        return tuple(normalized)
