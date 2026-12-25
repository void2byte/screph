"""Qt-free ports used to assemble a CV panel for a concrete role."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from types import MappingProxyType
from typing import Any, Callable, Mapping, Protocol

import numpy as np

from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVRecipeInputSource,
)


CV_PANEL_COMPILED_ARTIFACT_SCHEMA_VERSION = (
    "screph.cv_panel_compiled_artifact.v1"
)
CV_PANEL_COMPILED_ARTIFACT_MAX_SPEC_BYTES = 512 * 1024


def _plain_copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain_copy(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_copy(item) for item in value]
    return deepcopy(value)


def _freeze_plain(value: Any) -> Any:
    copied = _plain_copy(value)
    if isinstance(copied, dict):
        return MappingProxyType(
            {str(key): _freeze_plain(item) for key, item in copied.items()}
        )
    if isinstance(copied, list):
        return tuple(_freeze_plain(item) for item in copied)
    return copied


@dataclass(frozen=True, slots=True)
class CVPanelInputSnapshot:
    image: Any
    rect: tuple[float, float, float, float]
    canonical_source_ref: str
    source_revision: int
    context_revision: int
    data_kind: str = "image"
    presentation_id: str = ""
    material_revision: int = 0
    applied_pipeline_revision: int = 0
    pane_id: str = ""
    roi_input_token: Mapping[str, Any] = field(default_factory=dict)
    ancestor_execution_recipe: Mapping[str, Any] = field(default_factory=dict)
    scope_token: Mapping[str, Any] = field(default_factory=dict)
    canonical_source_sha256: str = ""
    selection_geometry: Mapping[str, Any] = field(default_factory=dict)
    roi_shape_mask: Any = None

    def __post_init__(self) -> None:
        if not self.canonical_source_ref:
            raise ValueError("CV panel input requires canonical_source_ref")
        if len(tuple(self.rect)) != 4:
            raise ValueError("CV panel input rect must have four coordinates")
        if min(
            int(self.source_revision),
            int(self.context_revision),
            int(self.material_revision),
            int(self.applied_pipeline_revision),
        ) < 0:
            raise ValueError("CV panel input revisions must be non-negative")
        kind = str(self.data_kind or "").lower()
        if kind not in {"image", "mask"}:
            raise ValueError("CV panel input kind must be IMAGE or MASK")
        object.__setattr__(self, "data_kind", kind)
        if self.presentation_id and (
            self.material_revision <= 0 or self.applied_pipeline_revision <= 0
        ):
            raise ValueError(
                "presentation input requires material and applied-pipeline revisions"
            )
        token = _plain_copy(self.roi_input_token or {})
        ancestor = _plain_copy(self.ancestor_execution_recipe or {})
        scope = _plain_copy(self.scope_token or {})
        geometry = _plain_copy(self.selection_geometry or {})
        if (
            not isinstance(token, dict)
            or not isinstance(ancestor, dict)
            or not isinstance(scope, dict)
            or not isinstance(geometry, dict)
        ):
            raise TypeError(
                "ROI input token, geometry, scope token and ancestor recipe must be objects"
            )
        if ancestor:
            recipe = CVExecutionRecipeGraph.from_dict(ancestor)
            if recipe.lineage.source_revision != self.source_revision:
                raise ValueError("ancestor recipe source revision does not match input")
            if recipe.lineage.context_revision != self.context_revision:
                raise ValueError("ancestor recipe context revision does not match input")
        object.__setattr__(self, "roi_input_token", _freeze_plain(token))
        object.__setattr__(
            self,
            "ancestor_execution_recipe",
            _freeze_plain(ancestor),
        )
        object.__setattr__(self, "scope_token", _freeze_plain(scope))
        object.__setattr__(self, "selection_geometry", _freeze_plain(geometry))
        digest = str(self.canonical_source_sha256 or "").strip()
        if digest and (
            not digest.startswith("sha256:")
            or len(digest) != 71
            or any(character not in "0123456789abcdef" for character in digest[7:])
        ):
            raise ValueError(
                "CV panel canonical_source_sha256 must use sha256:<64 lowercase hex>"
            )
        object.__setattr__(self, "canonical_source_sha256", digest)
        mask = self.roi_shape_mask
        if mask is not None:
            normalized_mask = np.asarray(mask)
            if normalized_mask.ndim != 2 or normalized_mask.shape != self.image.shape[:2]:
                raise ValueError("CV panel ROI shape mask must match input image geometry")
            normalized_mask = np.where(normalized_mask > 0, 255, 0).astype(
                np.uint8,
                copy=False,
            ).copy()
            normalized_mask.setflags(write=False)
            object.__setattr__(self, "roi_shape_mask", normalized_mask)

    @property
    def lineage(self) -> CVExecutionLineage:
        return CVExecutionLineage(
            canonical_source_ref=self.canonical_source_ref,
            source_revision=self.source_revision,
            context_revision=self.context_revision,
            input_presentation_id=self.presentation_id,
            input_material_revision=self.material_revision,
            applied_pipeline_revision=self.applied_pipeline_revision,
        )

    def roi_input_token_payload(self) -> dict[str, Any]:
        """Detach nested immutable context containers for JSON transport."""
        return _plain_copy(self.roi_input_token)

    def recipe_input(self, *, input_id: str = "input") -> CVExecutionRecipeInput:
        shape = tuple(int(value) for value in tuple(getattr(self.image, "shape", ()) or ()))
        dtype = str(getattr(self.image, "dtype", "") or "")
        token = self.roi_input_token_payload()
        pixel_format = str(token.get("pixel_format") or "")
        if not pixel_format and dtype:
            channels = shape[2] if len(shape) >= 3 else 1
            pixel_format = f"{dtype}x{channels}"
        color_space = str(token.get("color_space") or "")
        if not color_space:
            color_space = "gray" if len(shape) < 3 or shape[2] == 1 else "bgr"
        return CVExecutionRecipeInput(
            input_id=input_id,
            source=(
                CVRecipeInputSource.PRESENTATION_MATERIAL
                if self.presentation_id
                else CVRecipeInputSource.CANONICAL_SOURCE
            ),
            data_kind=self.data_kind,
            source_ref=self.canonical_source_ref,
            source_revision=self.source_revision,
            context_revision=self.context_revision,
            presentation_id=self.presentation_id,
            material_revision=self.material_revision,
            applied_pipeline_revision=self.applied_pipeline_revision,
            pixel_format=pixel_format,
            color_space=color_space,
            shape=shape,
            dtype=dtype,
            coordinate_space=str(
                token.get("material_space") or "source_image_px"
            ),
            mapping_ref=str(token.get("mapping_ref") or "identity"),
        )


@dataclass(frozen=True, slots=True)
class CVPanelCompiledArtifact:
    """Exact named authored artifact captured through the recipe owner.

    The value is immutable and JSON-only so Sequence and other consumers can
    carry the exact authored spec and compiled-plan identity without reading
    editor widgets or re-resolving a mutable named entry at execution time.
    """

    artifact_ref: str
    artifact_name: str
    spec_kind: str
    spec_id: str
    semantic_revision: int
    layout_revision: int
    semantic_digest: str
    artifact_digest: str
    cv_mode: str
    execution_family: str
    spec_json: str
    compiled_plan_schema_version: str
    compiled_plan_digest: str
    schema_version: str = CV_PANEL_COMPILED_ARTIFACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != CV_PANEL_COMPILED_ARTIFACT_SCHEMA_VERSION:
            raise ValueError("Unsupported compiled artifact schema.")
        for name, value in (
            ("artifact_ref", self.artifact_ref),
            ("artifact_name", self.artifact_name),
            ("spec_id", self.spec_id),
            ("cv_mode", self.cv_mode),
            ("execution_family", self.execution_family),
            ("compiled_plan_schema_version", self.compiled_plan_schema_version),
        ):
            if not str(value or "").strip():
                raise ValueError(f"{name} must not be empty.")
        if self.spec_kind not in {"linear_pipeline", "method_graph"}:
            raise ValueError("Unsupported compiled artifact spec_kind.")
        if self.execution_family not in {"frame", "temporal"}:
            raise ValueError("Unsupported compiled artifact execution_family.")
        if min(self.semantic_revision, self.layout_revision) < 0:
            raise ValueError("Compiled artifact revisions must be non-negative.")
        for name, value in (
            ("semantic_digest", self.semantic_digest),
            ("artifact_digest", self.artifact_digest),
            ("compiled_plan_digest", self.compiled_plan_digest),
        ):
            normalized = str(value or "").strip().lower()
            if len(normalized) != 64 or any(
                character not in "0123456789abcdef"
                for character in normalized
            ):
                raise ValueError(f"{name} must be a SHA-256 digest.")
            object.__setattr__(self, name, normalized)
        try:
            payload = json.loads(self.spec_json)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("spec_json must contain valid JSON.") from exc
        if not isinstance(payload, Mapping):
            raise ValueError("Compiled artifact spec must be an object.")
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        if canonical != self.spec_json:
            raise ValueError("spec_json must use canonical JSON encoding.")
        encoded = canonical.encode("utf-8")
        if len(encoded) > CV_PANEL_COMPILED_ARTIFACT_MAX_SPEC_BYTES:
            raise ValueError("Compiled artifact spec exceeds its byte budget.")
        if hashlib.sha256(encoded).hexdigest() != self.artifact_digest:
            raise ValueError("Compiled artifact payload digest mismatch.")
        revision = payload.get("revision")
        if (
            str(payload.get("spec_kind") or "") != self.spec_kind
            or str(payload.get("spec_id") or "") != self.spec_id
            or not isinstance(revision, Mapping)
            or int(revision.get("semantic", -1)) != self.semantic_revision
            or int(revision.get("layout", -1)) != self.layout_revision
        ):
            raise ValueError(
                "Compiled artifact payload identity does not match its envelope."
            )
        if not self.artifact_ref.endswith(
            f":{self.spec_id}:{self.artifact_digest}"
        ):
            raise ValueError("Compiled artifact ref does not match its payload.")

    @property
    def spec(self) -> dict[str, Any]:
        return json.loads(self.spec_json)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "artifact_ref": self.artifact_ref,
            "artifact_name": self.artifact_name,
            "spec_kind": self.spec_kind,
            "spec_id": self.spec_id,
            "semantic_revision": self.semantic_revision,
            "layout_revision": self.layout_revision,
            "semantic_digest": self.semantic_digest,
            "artifact_digest": self.artifact_digest,
            "cv_mode": self.cv_mode,
            "execution_family": self.execution_family,
            "spec_json": self.spec_json,
            "compiled_plan_schema_version": (
                self.compiled_plan_schema_version
            ),
            "compiled_plan_digest": self.compiled_plan_digest,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVPanelCompiledArtifact":
        if not isinstance(value, Mapping):
            raise TypeError("Compiled artifact payload must be an object.")
        payload = dict(value)
        expected = {
            "schema_version",
            "artifact_ref",
            "artifact_name",
            "spec_kind",
            "spec_id",
            "semantic_revision",
            "layout_revision",
            "semantic_digest",
            "artifact_digest",
            "cv_mode",
            "execution_family",
            "spec_json",
            "compiled_plan_schema_version",
            "compiled_plan_digest",
        }
        if set(payload) != expected:
            raise ValueError("Compiled artifact payload keys are invalid.")
        for name in ("semantic_revision", "layout_revision"):
            if isinstance(payload[name], bool) or not isinstance(
                payload[name],
                int,
            ):
                raise TypeError(
                    f"Compiled artifact {name} must be an integer."
                )
        return cls(**payload)

    def to_execution_definition(self) -> dict[str, Any]:
        if self.spec_kind == "linear_pipeline":
            kind = "named_linear_pipeline"
        elif self.execution_family == "temporal":
            kind = "named_temporal_method_flow"
        else:
            kind = "named_frame_method_flow"
        return {
            "kind": kind,
            "artifact_ref": self.artifact_ref,
            "artifact_name": self.artifact_name,
            "artifact_digest": self.artifact_digest,
            "spec_kind": self.spec_kind,
            "spec_id": self.spec_id,
            "semantic_revision": self.semantic_revision,
            "layout_revision": self.layout_revision,
            "semantic_digest": self.semantic_digest,
            "cv_mode": self.cv_mode,
            "execution_family": self.execution_family,
            "compiled_plan_schema_version": (
                self.compiled_plan_schema_version
            ),
            "compiled_plan_digest": self.compiled_plan_digest,
            "spec": self.spec,
        }


class CVPanelInputPort(Protocol):
    def capture_active_region_draft(
        self,
        panel: Any,
    ) -> CVPanelInputSnapshot | None: ...

    def capture_selected_roi(self, panel: Any) -> CVPanelInputSnapshot | None: ...

    def capture_full_image(self, panel: Any) -> CVPanelInputSnapshot | None: ...

    def capture_full_material(self, panel: Any) -> CVPanelInputSnapshot | None:
        """Exact enclosing IMAGE for inspection; does not select CV execution scope."""
        ...


class CVPanelSettingsPort(Protocol):
    @property
    def parameter_store(self) -> Any: ...

    def worker_snapshot(self) -> dict[str, Any]: ...


class CVPanelStatePort(Protocol):
    def load(self) -> dict[str, Any]: ...

    def save(self, state: Mapping[str, Any]) -> None: ...


class CVPanelResultPort(Protocol):
    def publish(self, result: Any) -> None: ...


class CVPanelHistoryPort(Protocol):
    def record(self, panel: Any) -> None: ...

    def undo(self, panel: Any) -> None: ...

    def redo(self, panel: Any) -> None: ...

    def sync(self, panel: Any, element_id: str | None, **kwargs: Any) -> bool: ...

    def discard(self, panel: Any, element_id: str | None) -> int: ...

    def clear(self, panel: Any) -> None: ...


class CVPanelOverlayPort(Protocol):
    def publish(self, panel: Any) -> None: ...

    def clear(self, panel: Any) -> None: ...


class CVPanelRecipePort(Protocol):
    def bind_named_graph_artifact_owner(self, owner: Any | None) -> None: ...

    def list_compiled_artifacts(
        self,
        *,
        panel: Any,
    ) -> tuple[CVPanelCompiledArtifact, ...]: ...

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
    ) -> CVExecutionRecipeGraph: ...

    def capture_compiled_artifact(
        self,
        *,
        panel: Any,
        artifact_ref: str,
    ) -> CVPanelCompiledArtifact: ...

    def publish_linear_artifact(
        self,
        *,
        panel: Any,
        artifact_name: str,
        overwrite: bool = False,
    ) -> CVPanelCompiledArtifact: ...

    def publish_graph_artifact(
        self,
        *,
        panel: Any,
        artifact_name: str,
        overwrite: bool = False,
    ) -> CVPanelCompiledArtifact: ...


class CVPanelJobPort(Protocol):
    # completed(request, worker_result, publication) is emitted only after the
    # result owner returned its publication acknowledgement.
    completed: Any
    # CVRunJournal of the job owner: every admitted run, including failed ones.
    runs: Any

    @property
    def active_request(self) -> Any: ...

    @property
    def is_running(self) -> bool: ...

    def submit(self, request: Any, callback: Callable[[Any], Any]) -> bool: ...

    def cancel(self, reason: str = "") -> bool: ...

    def shutdown(self) -> None: ...


class InMemorySettingsManager:
    """Settings-compatible store scoped to one presentation panel."""

    def __init__(self, payload: Mapping[str, Any] | None = None) -> None:
        self._payload = _plain_copy(payload or {})

    def get_setting(
        self,
        key: str,
        default: Any = None,
        expected_type: type | None = None,
    ) -> Any:
        current: Any = self._payload
        for part in str(key or "").split("."):
            if not isinstance(current, dict) or part not in current:
                return deepcopy(default)
            current = current[part]
        value = deepcopy(current)
        if expected_type is not None and not isinstance(value, expected_type):
            return deepcopy(default)
        return value

    def set_setting(self, key: str, value: Any) -> bool:
        parts = [part for part in str(key or "").split(".") if part]
        if not parts:
            return False
        current = self._payload
        for part in parts[:-1]:
            child = current.get(part)
            if not isinstance(child, dict):
                child = {}
                current[part] = child
            current = child
        current[parts[-1]] = deepcopy(value)
        return True

    def get(self, key: str, default: Any = None) -> Any:
        return self.get_setting(key, default)

    def get_all_settings(self) -> dict[str, Any]:
        return deepcopy(self._payload)

    def get_all(self) -> dict[str, Any]:
        return self.get_all_settings()

    def replace_all_settings(self, payload: Mapping[str, Any] | None) -> None:
        self._payload = _plain_copy(payload or {})


@dataclass(slots=True)
class LocalCVPanelSettingsPort:
    runtime_snapshot: Mapping[str, Any] = field(default_factory=dict)
    initial_parameters: Mapping[str, Any] = field(default_factory=dict)
    _store: InMemorySettingsManager = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._store = InMemorySettingsManager(self.initial_parameters)
        self.runtime_snapshot = _plain_copy(self.runtime_snapshot or {})

    @property
    def parameter_store(self) -> InMemorySettingsManager:
        return self._store

    def worker_snapshot(self) -> dict[str, Any]:
        return _plain_copy(self.runtime_snapshot or {})


@dataclass(slots=True)
class LocalCVPanelStatePort:
    state: dict[str, Any] = field(default_factory=dict)
    on_save: Callable[[dict[str, Any]], None] | None = None

    def load(self) -> dict[str, Any]:
        return deepcopy(self.state)

    def save(self, state: Mapping[str, Any]) -> None:
        self.state = deepcopy(dict(state or {}))
        if self.on_save is not None:
            self.on_save(deepcopy(self.state))


@dataclass(slots=True)
class CallbackResultPort:
    callback: Callable[[Any], None] | None = None
    last_result: Any = None

    def publish(self, result: Any) -> None:
        self.last_result = result
        if self.callback is not None:
            self.callback(result)


class DisabledHistoryPort:
    def record(self, panel: Any) -> None:
        del panel

    def undo(self, panel: Any) -> None:
        del panel

    def redo(self, panel: Any) -> None:
        del panel

    def sync(self, panel: Any, element_id: str | None, **kwargs: Any) -> bool:
        del panel, element_id, kwargs
        return False

    def discard(self, panel: Any, element_id: str | None) -> int:
        del panel, element_id
        return 0

    def clear(self, panel: Any) -> None:
        del panel


class DisabledOverlayPort:
    def publish(self, panel: Any) -> None:
        del panel

    def clear(self, panel: Any) -> None:
        del panel


@dataclass(slots=True)
class CVPanelContextPorts:
    input: CVPanelInputPort
    settings: CVPanelSettingsPort
    state: CVPanelStatePort
    result: CVPanelResultPort
    history: CVPanelHistoryPort
    overlay: CVPanelOverlayPort
    recipe: CVPanelRecipePort
    jobs: CVPanelJobPort | None = None
    prepare_saved_input: Callable[[Any], bool] | None = None
    close_callbacks: list[Callable[[], None]] = field(default_factory=list)
    _closed: bool = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.jobs is not None:
            self.jobs.shutdown()
        for callback in reversed(tuple(self.close_callbacks)):
            callback()
        self.close_callbacks.clear()
