"""Role adapters connecting CVPanel ports to the current Selector runtime."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
import json
from typing import Any, Callable, Mapping

import numpy as np

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.param_normalization import (
    normalize_external_cv_params,
)
from screen_selector.cv.methods.core.registry import (
    get_method,
    get_method_by_step_type,
    get_method_descriptor,
    get_method_descriptor_by_step_type,
)
from screen_selector.cv.panel.context_ports import (
    CallbackResultPort,
    CVPanelCompiledArtifact,
    CVPanelContextPorts,
    CVPanelInputSnapshot,
    DisabledHistoryPort,
    DisabledOverlayPort,
    LocalCVPanelSettingsPort,
    LocalCVPanelStatePort,
)
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVPanelExecutionContext,
)
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeBuilder,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVRecipeInputSource,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel


def _rect_tuple(rect: Any, image: np.ndarray) -> tuple[float, float, float, float]:
    if rect is not None and all(
        callable(getattr(rect, name, None)) for name in ("x", "y", "width", "height")
    ):
        return (
            float(rect.x()),
            float(rect.y()),
            float(rect.width()),
            float(rect.height()),
        )
    height, width = image.shape[:2]
    return (0.0, 0.0, float(width), float(height))


def _source_identity(main_window: Any) -> str:
    canvas = getattr(main_window, "canvas_controller", None)
    for name in (
        "source_fingerprint",
        "current_source_fingerprint",
        "current_project_file_path",
    ):
        value = getattr(canvas, name, None)
        if value:
            return str(value)
    return "selector:canonical-source"


class MainPanelInputPort:
    """The only adapter allowed to use legacy Selector image access."""

    def __init__(self, main_window: Any, context: CVPanelExecutionContext) -> None:
        self._main_window = main_window
        self._context = context

    def _snapshot(self, panel: Any, image: np.ndarray, rect: Any) -> CVPanelInputSnapshot:
        selection_getter = getattr(panel, "current_selection_context_token", None)
        selection = selection_getter() if callable(selection_getter) else None
        source_revision = int(
            getattr(selection, "source_revision", self._context.context_token.source_revision)
        )
        context_revision = int(
            getattr(selection, "geometry_revision", self._context.context_token.context_revision)
        )
        source_ref = str(getattr(selection, "source_ref", "") or "")
        return CVPanelInputSnapshot(
            image=image,
            rect=_rect_tuple(rect, image),
            canonical_source_ref=source_ref or _source_identity(self._main_window),
            source_revision=source_revision,
            context_revision=context_revision,
        )

    def capture_selected_roi(self, panel: Any) -> CVPanelInputSnapshot | None:
        router = getattr(panel, "roi_source_router", None)
        capture = getattr(router, "capture_selected_roi", None)
        if callable(capture):
            return capture(panel)
        from screen_selector.cv.utils import get_selected_roi

        image, rect = get_selected_roi(panel)
        if not isinstance(image, np.ndarray) or image.size <= 0:
            return None
        return self._snapshot(panel, image, rect)

    def capture_active_region_draft(
        self,
        panel: Any,
    ) -> CVPanelInputSnapshot | None:
        router = getattr(panel, "roi_source_router", None)
        capture = getattr(router, "capture_active_region_draft", None)
        return capture(panel) if callable(capture) else None

    def capture_full_image(self, panel: Any) -> CVPanelInputSnapshot | None:
        router = getattr(panel, "roi_source_router", None)
        capture = getattr(router, "capture_full_image", None)
        if callable(capture):
            return capture(panel)
        from screen_selector.cv.utils import qimage_to_numpy_bgr
        from screen_selector.cv.utils.source_image_guard import real_source_pixmap

        pixmap = real_source_pixmap(
            panel,
            operation="capture_full_image_apply_request",
            show_dialog=True,
        )
        if pixmap is None:
            return None
        image = qimage_to_numpy_bgr(pixmap.toImage())
        return self._snapshot(panel, image, None)

    def capture_full_material(self, panel: Any) -> CVPanelInputSnapshot | None:
        router = getattr(panel, "roi_source_router", None)
        if router is not None:
            return router.capture_full_material(panel)
        return self.capture_full_image(panel)

    def capture_pinned_source(self, panel: Any) -> CVPanelInputSnapshot | None:
        """Explicit canonical input for a pinned draft, independent of inspection panes."""
        from screen_selector.cv.utils import qimage_to_numpy_bgr
        canvas = self._main_window.canvas_controller
        source = canvas.image_source
        if source is None or source.image.isNull():
            return None
        image = qimage_to_numpy_bgr(source.image)
        return CVPanelInputSnapshot(
            image=image, rect=_rect_tuple(None, image),
            canonical_source_ref=str(source.source_ref or source.context.source_image_ref),
            source_revision=int(canvas.source_revision), context_revision=int(canvas.context_revision),
            scope_token={"frame_ref": source.frame_ref},
        )


class FixedPresentationInputPort:
    """Input port whose material provider is owned by one presentation session."""

    def __init__(
        self,
        provider: Callable[[], CVPanelInputSnapshot],
    ) -> None:
        self._provider = provider

    def capture_selected_roi(self, panel: Any) -> CVPanelInputSnapshot | None:
        del panel
        return self.capture_full_image(None)

    def capture_active_region_draft(
        self,
        panel: Any,
    ) -> CVPanelInputSnapshot | None:
        del panel
        return None

    def capture_full_image(self, panel: Any) -> CVPanelInputSnapshot | None:
        del panel
        snapshot = self._provider()
        if not isinstance(snapshot, CVPanelInputSnapshot):
            raise TypeError("presentation input provider must return CVPanelInputSnapshot")
        if snapshot.data_kind != "image":
            raise ValueError("presentation CV panel requires exact IMAGE material")
        return snapshot

    def capture_full_material(self, panel: Any) -> CVPanelInputSnapshot | None:
        return self.capture_full_image(panel)


class MainPanelSettingsPort:
    def __init__(self, settings_manager: Any) -> None:
        if settings_manager is None:
            raise RuntimeError("main CV panel requires Selector settings manager")
        self._manager = settings_manager

    @property
    def parameter_store(self) -> Any:
        return self._manager

    def worker_snapshot(self) -> dict[str, Any]:
        getter = getattr(self._manager, "get_all_settings", None)
        if not callable(getter):
            getter = getattr(self._manager, "get_all", None)
        if not callable(getter):
            raise RuntimeError("settings manager has no snapshot API")
        payload = getter()
        if not isinstance(payload, dict):
            raise TypeError("settings snapshot root must be an object")
        return deepcopy(payload)


class MainPanelHistoryPort:
    def record(self, panel: Any) -> None:
        from screen_selector.cv.history import save_to_history

        save_to_history(panel)

    def undo(self, panel: Any) -> None:
        from screen_selector.cv.history import undo

        undo(panel)

    def redo(self, panel: Any) -> None:
        from screen_selector.cv.history import redo

        redo(panel)

    def sync(self, panel: Any, element_id: str | None, **kwargs: Any) -> bool:
        from screen_selector.cv.history import sync_to_selected_element

        return bool(sync_to_selected_element(panel, element_id, **kwargs))

    def discard(self, panel: Any, element_id: str | None) -> int:
        from screen_selector.cv.history import discard_element_history

        return int(discard_element_history(panel, element_id))

    def clear(self, panel: Any) -> None:
        manager = getattr(panel, "_history_manager", None)
        if manager is not None:
            manager.clear()


class MainPanelOverlayPort:
    def publish(self, panel: Any) -> None:
        from screen_selector.cv.panel import overlay

        overlay.update_overlay_for_roi(panel)

    def clear(self, panel: Any) -> None:
        from screen_selector.cv.panel import overlay

        overlay.clear_overlay(panel)


class DefaultCVPanelRecipePort:
    """One recipe capture path for single, linear and graph executions."""

    _NAMED_ARTIFACT_REF_PREFIX = "cv-panel-named-artifact:v1"

    def __init__(self, named_graph_artifact_owner: Any | None = None) -> None:
        self._named_graph_artifact_owner = named_graph_artifact_owner

    def bind_named_graph_artifact_owner(self, owner: Any | None) -> None:
        """Bind the composition-owned project artifact seam."""

        if owner is not None:
            for method_name in (
                "list_compiled_artifacts",
                "capture_compiled_artifact",
                "publish_compiled_artifact",
            ):
                if not callable(getattr(owner, method_name, None)):
                    raise TypeError(
                        "Named graph artifact owner does not implement "
                        f"{method_name}()."
                    )
        self._named_graph_artifact_owner = owner

    @staticmethod
    def _builder_for_mode(cv_mode: Any) -> CVExecutionRecipeBuilder:
        def descriptor(method_key: str):
            return (
                get_method_descriptor_by_step_type(
                    method_key,
                    cv_mode=cv_mode,
                )
                or get_method_descriptor(
                    method_key,
                    cv_mode=cv_mode,
                )
            )

        def normalize(
            method_key: str,
            params: Mapping[str, Any],
        ) -> dict[str, Any]:
            method = (
                get_method_by_step_type(
                    method_key,
                    cv_mode=cv_mode,
                )
                or get_method(
                    method_key,
                    cv_mode=cv_mode,
                )
            )
            if method is None:
                return {}
            schema = tuple(method.get_params_schema(None) or ())
            return normalize_external_cv_params(
                str(getattr(method, "name", method_key) or method_key),
                params,
                cv_mode=cv_mode,
                schema=schema,
            )

        return CVExecutionRecipeBuilder(
            descriptor_resolver=descriptor,
            params_normalizer=normalize,
        )

    def list_compiled_artifacts(
        self,
        *,
        panel: Any,
    ) -> tuple[CVPanelCompiledArtifact, ...]:
        """Project linear and injected graph owners as one typed view."""

        from screen_selector.cv.pipeline.artifact_repository import (
            named_pipeline_repository_for_panel,
        )

        repository = named_pipeline_repository_for_panel(panel)
        linear = (
            tuple(
                self._compile_authored_spec(
                    artifact_name=name,
                    spec=repository.load(name),
                )
                for name in repository.list_names()
            )
            if repository is not None
            else ()
        )
        owner = self._named_graph_artifact_owner
        graph = (
            tuple(owner.list_compiled_artifacts())
            if owner is not None
            else ()
        )
        if any(
            not isinstance(item, CVPanelCompiledArtifact)
            or item.spec_kind != "method_graph"
            for item in graph
        ):
            raise RuntimeError(
                "Named graph artifact owner returned an invalid snapshot."
            )
        combined = (*linear, *graph)
        refs = tuple(item.artifact_ref for item in combined)
        if len(refs) != len(set(refs)):
            raise RuntimeError(
                "Named CV artifact owners returned duplicate identities."
            )
        return combined

    def capture_compiled_artifact(
        self,
        *,
        panel: Any,
        artifact_ref: str,
    ) -> CVPanelCompiledArtifact:
        """Resolve one exact artifact through its existing owner."""

        normalized_ref = str(artifact_ref or "").strip()
        matches = tuple(
            item
            for item in self.list_compiled_artifacts(panel=panel)
            if item.artifact_ref == normalized_ref
        )
        if len(matches) != 1:
            raise RuntimeError(
                "Named CV artifact ref is stale or unavailable."
            )
        return matches[0]

    def publish_linear_artifact(
        self,
        *,
        panel: Any,
        artifact_name: str,
        overwrite: bool = False,
    ) -> CVPanelCompiledArtifact:
        """Compile before saving, then read back the exact named linear recipe."""
        from screen_selector.cv.pipeline.artifact_repository import (
            named_pipeline_repository_for_panel,
        )

        repository = named_pipeline_repository_for_panel(panel)
        if repository is None:
            raise RuntimeError("Named linear artifact owner is unavailable.")
        normalized_name = repository.normalize_name(artifact_name)
        if any(item.spec_kind != "linear_pipeline" and item.artifact_name.casefold() == normalized_name.casefold()
               for item in self.list_compiled_artifacts(panel=panel)):
            raise ValueError("A graph named artifact already uses this name.")
        editor = getattr(panel, "pipeline_editor", None)
        get_spec = getattr(editor, "get_spec", None)
        if not callable(get_spec):
            raise RuntimeError("CV panel has no public linear authoring snapshot seam.")
        spec = get_spec()
        compiled = self._compile_authored_spec(artifact_name=normalized_name, spec=spec)
        if compiled.spec_kind != "linear_pipeline":
            raise ValueError("Named linear publication requires a linear pipeline.")
        repository.save(normalized_name, spec, overwrite=bool(overwrite))
        published = self.capture_compiled_artifact(panel=panel, artifact_ref=compiled.artifact_ref)
        if published != compiled:
            raise RuntimeError("Named linear owner did not read back the exact artifact.")
        return published

    def publish_graph_artifact(
        self,
        *,
        panel: Any,
        artifact_name: str,
        overwrite: bool = False,
    ) -> CVPanelCompiledArtifact:
        """Compile and publish the current graph through the project owner."""

        owner = self._named_graph_artifact_owner
        if owner is None:
            raise RuntimeError(
                "Named graph artifact owner is unavailable."
            )
        editor = getattr(panel, "pipeline_editor", None)
        get_graph_spec = getattr(editor, "get_graph_spec", None)
        if not callable(get_graph_spec):
            raise RuntimeError(
                "CV panel has no public graph authoring snapshot seam."
            )
        normalized_name = " ".join(
            str(artifact_name or "").split()
        ).strip()
        from screen_selector.cv.pipeline.artifact_repository import (
            named_pipeline_repository_for_panel,
        )

        linear_repository = named_pipeline_repository_for_panel(panel)
        if (
            linear_repository is not None
            and normalized_name.casefold()
            in {
                name.casefold()
                for name in linear_repository.list_names()
            }
        ):
            raise ValueError(
                "A linear named artifact already uses this name."
            )
        compiled = self._compile_authored_spec(
            artifact_name=normalized_name,
            spec=get_graph_spec(),
        )
        published = owner.publish_compiled_artifact(
            compiled,
            overwrite=bool(overwrite),
        )
        if (
            not isinstance(published, CVPanelCompiledArtifact)
            or published != compiled
        ):
            raise RuntimeError(
                "Named graph owner did not read back the exact artifact."
            )
        return published

    @classmethod
    def _compile_authored_spec(
        cls,
        *,
        artifact_name: str,
        spec: Any,
    ) -> CVPanelCompiledArtifact:
        from screen_selector.cv.pipeline.spec_identity import CVSpecKind

        from screen_selector.cv.pipeline.spec_identity import parse_spec_kind

        spec_kind = parse_spec_kind(getattr(spec, "spec_kind", ""))
        if spec_kind is CVSpecKind.LINEAR_PIPELINE:
            from screen_selector.cv.pipeline.compiler import (
                compile_pipeline_spec,
            )
            from screen_selector.cv.pipeline.models import (
                deserialize_pipeline_spec_strict,
                pipeline_spec_semantic_digest,
                serialize_pipeline_spec,
            )

            payload = serialize_pipeline_spec(spec)
            spec = deserialize_pipeline_spec_strict(payload)
            plan = compile_pipeline_spec(spec)
            if not plan.compatible or not plan.operations:
                code = str(plan.issue_code or "linear_plan_unavailable")
                raise ValueError(
                    "Named linear artifact is not compilable: "
                    f"{code}."
                )
            cv_mode = str(plan.cv_mode or "")
            execution_family = str(plan.execution_family or "")
            plan_schema_version = str(plan.plan_schema_version or "")
            plan_digest = str(plan.plan_digest or "")
            semantic_digest = pipeline_spec_semantic_digest(spec)
        else:
            from screen_selector.cv.pipeline.method_graph_ui.models import (
                deserialize_graph_spec_strict,
                graph_spec_semantic_digest,
                serialize_graph_spec,
            )

            payload = serialize_graph_spec(spec)
            spec = deserialize_graph_spec_strict(payload)
            cv_mode = str(
                getattr(getattr(spec, "cv_mode", None), "value", "")
                or getattr(spec, "cv_mode", "")
                or ""
            )
            execution_family = str(
                getattr(spec, "execution_family", "") or ""
            )
            if execution_family == "temporal":
                from screen_selector.cv.temporal.graph import (
                    temporal_graph_from_method_flow,
                    temporal_graph_plan_digest,
                    temporal_graph_plan_payload,
                )

                temporal_plan = temporal_graph_from_method_flow(spec)
                plan_payload = temporal_graph_plan_payload(temporal_plan)
                plan_schema_version = str(
                    plan_payload.get("schema_version") or ""
                )
                plan_digest = temporal_graph_plan_digest(temporal_plan)
            else:
                from screen_selector.cv.pipeline.method_graph_ui.compiler import (
                    compile_graph_spec,
                )

                plan = compile_graph_spec(spec)
                if not plan.compatible:
                    codes = tuple(
                        str(item or "")
                        for item in tuple(plan.issues or ())
                        if str(item or "")
                    )
                    raise ValueError(
                        "Named graph artifact is not compilable: "
                        + (", ".join(codes) or "graph_plan_unavailable")
                        + "."
                    )
                cv_mode = str(plan.cv_mode or cv_mode)
                execution_family = str(
                    plan.execution_family or execution_family
                )
                plan_schema_version = str(plan.plan_schema_version or "")
                plan_digest = str(plan.plan_digest or "")
            semantic_digest = graph_spec_semantic_digest(spec)
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        artifact_digest = hashlib.sha256(
            canonical.encode("utf-8")
        ).hexdigest()
        normalized_name = " ".join(
            str(artifact_name or "").split()
        ).strip()
        if not normalized_name:
            raise ValueError("Named CV artifact name must not be empty.")
        name_digest = hashlib.sha256(
            normalized_name.casefold().encode("utf-8")
        ).hexdigest()[:16]
        spec_id = str(getattr(spec, "spec_id", "") or "").strip()
        artifact_ref = (
            f"{cls._NAMED_ARTIFACT_REF_PREFIX}:"
            f"{spec_kind.value}:{name_digest}:{spec_id}:"
            f"{artifact_digest}"
        )
        revision = getattr(spec, "revision", None)
        return CVPanelCompiledArtifact(
            artifact_ref=artifact_ref,
            artifact_name=normalized_name,
            spec_kind=spec_kind.value,
            spec_id=spec_id,
            semantic_revision=int(
                getattr(revision, "semantic", 0) or 0
            ),
            layout_revision=int(
                getattr(revision, "layout", 0) or 0
            ),
            semantic_digest=semantic_digest,
            artifact_digest=artifact_digest,
            cv_mode=cv_mode,
            execution_family=execution_family,
            spec_json=canonical,
            compiled_plan_schema_version=plan_schema_version,
            compiled_plan_digest=plan_digest,
        )

    def _bind_named_artifact_identity(
        self,
        *,
        panel: Any,
        spec: Any,
        recipe: CVExecutionRecipeGraph,
    ) -> CVExecutionRecipeGraph:
        try:
            candidates = self.list_compiled_artifacts(panel=panel)
        except Exception:
            return replace(
                recipe,
                execution_settings={
                    **dict(recipe.execution_settings),
                    "authored_artifact": {
                        "status": "unavailable",
                        "issue_codes": [
                            "named_cv_artifact_owner_unavailable"
                        ],
                    },
                },
            )
        spec_kind = str(
            getattr(
                getattr(spec, "spec_kind", None),
                "value",
                getattr(spec, "spec_kind", ""),
            )
            or ""
        )
        current = self._compile_authored_spec(
            artifact_name="current",
            spec=spec,
        )
        matches = tuple(
            item
            for item in candidates
            if (
                item.spec_id == current.spec_id
                and item.artifact_digest == current.artifact_digest
            )
        )
        if not matches:
            return recipe
        if len(matches) > 1:
            preferred = ()
            if spec_kind == "linear_pipeline":
                try:
                    from screen_selector.cv.pipeline.persistence import (
                        load_last_preset_name,
                    )

                    preferred_name = str(
                        load_last_preset_name(panel) or ""
                    ).strip()
                except Exception:
                    preferred_name = ""
                preferred = tuple(
                    item
                    for item in matches
                    if item.artifact_name == preferred_name
                )
            if len(preferred) != 1:
                return replace(
                    recipe,
                    execution_settings={
                        **dict(recipe.execution_settings),
                        "authored_artifact": {
                            "status": "unavailable",
                            "issue_codes": [
                                "named_cv_artifact_identity_ambiguous"
                            ],
                        },
                    },
                )
            compiled = preferred[0]
        else:
            compiled = matches[0]
        recipe_plan_digest = str(
            recipe.execution_settings.get("compiled_plan_digest") or ""
        )
        if recipe_plan_digest != compiled.compiled_plan_digest:
            raise ValueError(
                "Named artifact compiled-plan digest does not match "
                "the execution recipe."
            )
        return replace(
            recipe,
            execution_settings={
                **dict(recipe.execution_settings),
                "authored_artifact": {
                    "status": "ready",
                    "artifact_ref": compiled.artifact_ref,
                    "artifact_name": compiled.artifact_name,
                    "artifact_digest": compiled.artifact_digest,
                    "spec_kind": compiled.spec_kind,
                    "spec_id": compiled.spec_id,
                    "semantic_revision": compiled.semantic_revision,
                    "semantic_digest": compiled.semantic_digest,
                    "compiled_plan_digest": (
                        compiled.compiled_plan_digest
                    ),
                },
            },
        )

    def capture(
        self,
        *,
        panel: Any,
        input_snapshot: CVPanelInputSnapshot,
        mode: str,
        ui_mode: str,
        params: Mapping[str, Any],
        pipeline_json: str,
        method_flow_json: str,
        settings_snapshot: Mapping[str, Any],
        recipe_id: str,
        presentation: bool,
    ) -> CVExecutionRecipeGraph:
        pipeline_spec = None
        graph_spec = None
        if mode == "Pipeline":
            if bool(pipeline_json) == bool(method_flow_json):
                raise ValueError(
                    "Pipeline recipe capture requires exactly one linear or graph snapshot"
                )
            if method_flow_json:
                from screen_selector.cv.pipeline.method_graph_ui.catalog import (
                    graph_spec_cv_mode,
                )
                from screen_selector.cv.pipeline.method_graph_ui.models import (
                    deserialize_graph_spec_strict,
                )

                graph_spec = deserialize_graph_spec_strict(
                    json.loads(method_flow_json)
                )
                resolved_cv_mode = graph_spec_cv_mode(graph_spec)
            else:
                from screen_selector.cv.pipeline.models import (
                    deserialize_pipeline_spec_strict,
                )

                pipeline_spec = deserialize_pipeline_spec_strict(
                    json.loads(pipeline_json)
                )
                resolved_cv_mode = pipeline_spec.cv_mode
        else:
            if presentation:
                catalog_mode = str(
                    getattr(
                        getattr(panel, "execution_context", None),
                        "method_catalog_mode",
                        "",
                    )
                    or ""
                )
                if not catalog_mode:
                    raise RuntimeError(
                        "Presentation execution context does not declare its CV catalog mode."
                    )
                resolved_cv_mode = AppMode(catalog_mode)
            else:
                resolved_cv_mode = cv_app_mode_for_panel(
                    panel,
                    context="CVExecutionRecipeCapture",
                )
                if resolved_cv_mode is None:
                    raise RuntimeError(
                        "CV execution recipe capture requires an injected settings "
                        "backend for non-presentation panels."
                    )
        builder = self._builder_for_mode(resolved_cv_mode)
        cv_mode_value = str(
            getattr(resolved_cv_mode, "value", resolved_cv_mode)
            or AppMode.GENERAL.value
        )

        derived_main = bool(
            not presentation
            and input_snapshot.presentation_id
            and input_snapshot.ancestor_execution_recipe
        )
        if not presentation and input_snapshot.presentation_id and not derived_main:
            raise ValueError(
                "main ROI presentation input requires immutable ancestor execution recipe"
            )
        base_lineage = input_snapshot.lineage
        base_input = input_snapshot.recipe_input()
        if derived_main:
            derived_input_contract = input_snapshot.recipe_input()
            base_lineage = CVExecutionLineage(
                canonical_source_ref=input_snapshot.canonical_source_ref,
                source_revision=input_snapshot.source_revision,
                context_revision=input_snapshot.context_revision,
            )
            base_input = CVExecutionRecipeInput(
                input_id="input",
                source=CVRecipeInputSource.CANONICAL_SOURCE,
                data_kind=input_snapshot.data_kind,
                source_ref=input_snapshot.canonical_source_ref,
                source_revision=input_snapshot.source_revision,
                context_revision=input_snapshot.context_revision,
                pixel_format=derived_input_contract.pixel_format,
                color_space=derived_input_contract.color_space,
                shape=derived_input_contract.shape,
                dtype=derived_input_contract.dtype,
                coordinate_space=derived_input_contract.coordinate_space,
                mapping_ref=derived_input_contract.mapping_ref,
            )
        common = {
            "recipe_id": recipe_id,
            "cv_mode": cv_mode_value,
            "lineage": base_lineage,
            "settings_snapshot": settings_snapshot,
            "resources": {},
            "presentation": presentation,
        }

        def finish(graph: CVExecutionRecipeGraph) -> CVExecutionRecipeGraph:
            if not derived_main:
                return graph
            return builder.compose_derived_roi(
                recipe_id=recipe_id,
                cv_mode=cv_mode_value,
                lineage=input_snapshot.lineage,
                ancestor=CVExecutionRecipeGraph.from_dict(
                    input_snapshot.ancestor_execution_recipe
                ),
                main_graph=graph,
                roi_rect=tuple(float(value) for value in input_snapshot.rect),
                roi_input_token=input_snapshot.roi_input_token,
            )

        if mode != "Pipeline":
            from screen_selector.cv.pipeline.spec_identity import (
                CVCatalogBinding,
            )

            return finish(
                builder.build_single(
                    **common,
                    input_contract=base_input,
                    method_key=mode,
                    params=params,
                    reproducibility=(
                        CVCatalogBinding().to_reproducibility()
                    ),
                )
            )

        if graph_spec is not None:
            from screen_selector.cv.pipeline.graph_recipe import (
                build_graph_execution_recipe,
            )

            graph_recipe = build_graph_execution_recipe(
                    builder=builder,
                    spec=graph_spec,
                    input_contract=base_input,
                    recipe_id=recipe_id,
                    cv_mode=cv_mode_value,
                    lineage=base_lineage,
                    settings_snapshot=settings_snapshot,
                    presentation=presentation,
                )
            return finish(
                self._bind_named_artifact_identity(
                    panel=panel,
                    spec=graph_spec,
                    recipe=graph_recipe,
                )
            )

        if pipeline_spec is None:
            raise ValueError("linear pipeline snapshot is unavailable")
        from screen_selector.cv.pipeline.compiled_values import (
            materialize_compiled_value,
        )
        from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
        from screen_selector.cv.pipeline.spec_identity import (
            CVCatalogBindingState,
            catalog_provenance_from_metadata,
        )

        compiled_plan = compile_pipeline_spec(pipeline_spec)
        if not compiled_plan.compatible:
            raise ValueError(
                "linear execution recipe requires a compatible compiled plan"
            )
        if not compiled_plan.operations:
            raise ValueError(
                "linear execution recipe requires at least one operation"
            )
        steps = [
            {
                "step_id": operation.operation_id,
                "method_key": operation.step_type,
                "params": materialize_compiled_value(
                    operation.canonical_params
                ),
            }
            for operation in compiled_plan.operations
        ]
        reproducibility = (
            compiled_plan.catalog_binding.to_reproducibility()
        )
        # Catalog identity proves authored semantics, not the implementation
        # that will execute them. Keep the unresolved runtime claim explicit.
        reproducibility["status"] = "non_reproducible"
        reproducibility["issues"] = list(
            dict.fromkeys(
                [
                    *reproducibility.get("issues", ()),
                    "implementation_identity_unresolved",
                ]
            )
        )
        execution_settings = {
            "spec_kind": compiled_plan.spec_kind,
            "execution_family": compiled_plan.execution_family,
            "authoring_spec_id": compiled_plan.authoring_spec_id,
            "authoring_semantic_revision": (
                compiled_plan.authoring_semantic_revision
            ),
            "authoring_semantic_digest": (
                compiled_plan.authoring_semantic_digest
            ),
            "compiled_plan_schema_version": (
                compiled_plan.plan_schema_version
            ),
            "compiled_plan_digest": compiled_plan.plan_digest,
            "compiled_output_operation_id": (
                compiled_plan.output_operation_id
            ),
        }
        if (
            compiled_plan.catalog_binding.state
            is CVCatalogBindingState.RESOLVED
        ):
            catalog_provenance = catalog_provenance_from_metadata(
                pipeline_spec.metadata,
                authored_steps={step.id: step.params for step in pipeline_spec.steps if step.enabled},
                authored_semantic_digest=(
                    compiled_plan.authoring_semantic_digest
                ),
            )
            if catalog_provenance:
                execution_settings["catalog_provenance"] = (
                    catalog_provenance
                )
        linear_recipe = builder.build_linear(
                **common,
                input_contract=base_input,
                steps=steps,
                execution_settings=execution_settings,
                declared_output_contract={
                    "root_node_id": "pipeline",
                    "data_kind": "result",
                    "compiled_result_binding": (
                        compiled_plan.result_binding.to_dict()
                    ),
                },
                reproducibility=reproducibility,
            )
        return finish(
            self._bind_named_artifact_identity(
                panel=panel,
                spec=pipeline_spec,
                recipe=linear_recipe,
            )
        )


def build_main_panel_execution_context(main_window: Any) -> CVPanelExecutionContext:
    owner_id = "main-roi"
    token = CVExecutionContextToken(
        owner_id=owner_id,
        source_revision=0,
        context_revision=0,
        request_revision=0,
    )
    return CVPanelExecutionContext.main_roi(owner_id=owner_id, context_token=token)


def build_main_panel_ports(
    main_window: Any,
    context: CVPanelExecutionContext,
) -> CVPanelContextPorts:
    if context.role is not CVPanelRole.MAIN_ROI:
        raise ValueError("main panel adapters require MAIN_ROI context")
    from screen_selector.selector.application.cv_saved_input import prepare_saved_cv_input

    return CVPanelContextPorts(
        input=MainPanelInputPort(main_window, context),
        settings=MainPanelSettingsPort(getattr(main_window, "settings_manager", None)),
        state=LocalCVPanelStatePort(),
        result=CallbackResultPort(),
        history=MainPanelHistoryPort(),
        overlay=MainPanelOverlayPort(),
        recipe=DefaultCVPanelRecipePort(),
        prepare_saved_input=lambda panel: prepare_saved_cv_input(main_window, panel),
    )


def build_presentation_panel_ports(
    *,
    context: CVPanelExecutionContext,
    input_provider: Callable[[], CVPanelInputSnapshot],
    state: Mapping[str, Any] | None = None,
    result_callback: Callable[[Any], None] | None = None,
    state_callback: Callable[[dict[str, Any]], None] | None = None,
    jobs=None,
) -> CVPanelContextPorts:
    if context.role is not CVPanelRole.PRESENTATION_FULL_IMAGE:
        raise ValueError("presentation adapters require PRESENTATION_FULL_IMAGE context")
    local_state = LocalCVPanelStatePort(dict(state or {}), state_callback)
    return CVPanelContextPorts(
        input=FixedPresentationInputPort(input_provider),
        settings=LocalCVPanelSettingsPort(
            runtime_snapshot=context.settings_snapshot,
            initial_parameters=local_state.load().get("parameter_store", {}),
        ),
        state=local_state,
        result=CallbackResultPort(result_callback),
        history=DisabledHistoryPort(),
        overlay=DisabledOverlayPort(),
        recipe=DefaultCVPanelRecipePort(),
        jobs=jobs,
    )


def next_request_context(
    panel: Any,
    *,
    source_revision: int | None = None,
    context_revision: int | None = None,
) -> CVPanelExecutionContext:
    context = getattr(panel, "execution_context", None)
    if not isinstance(context, CVPanelExecutionContext):
        raise RuntimeError("CV panel has no execution context")
    revision = int(getattr(panel, "_cv_request_revision", 0)) + 1
    panel._cv_request_revision = revision
    token = replace(
        context.context_token,
        request_revision=revision,
        source_revision=(
            context.context_token.source_revision
            if source_revision is None
            else int(source_revision)
        ),
        context_revision=(
            context.context_token.context_revision
            if context_revision is None
            else int(context_revision)
        ),
    )
    updated = replace(context, context_token=token)
    panel.execution_context = updated
    return updated
