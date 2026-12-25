"""Small contracts; Qt widgets and actions remain owned by their creating plugin.

Plugins are trusted Python code, not a sandbox. No application singleton or
private CVPanel is part of this public API. Read docs/plugins/GUIDE.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol
from application_plugins.api import PluginHandle
from .platforms import PlatformSpec

API_VERSION = 1


@dataclass(frozen=True)
class ProcessingPolicy:
    allowed_steps: frozenset[str] | None = None
    hidden_surfaces: frozenset[str] = frozenset()
    allow_temporal_structure: bool = True

    def allows(self, step: str) -> bool:
        return self.allowed_steps is None or step in self.allowed_steps

    def intersect(self, other: ProcessingPolicy) -> ProcessingPolicy:
        allowed = (other.allowed_steps if self.allowed_steps is None else
                   self.allowed_steps if other.allowed_steps is None else
                   self.allowed_steps & other.allowed_steps)
        return ProcessingPolicy(allowed, self.hidden_surfaces | other.hidden_surfaces,
                                self.allow_temporal_structure and other.allow_temporal_structure)


@dataclass(frozen=True)
class ImageSnapshot:
    image: Any  # detached numpy BGR/gray image; never a mutable owner buffer
    source_ref: str
    source_revision: int
    rect: tuple[float, float, float, float]


class ExtensionHost(Protocol):
    """GUI-thread port. add_widget/add_action accept ordinary Qt objects.

    Supported slots: cv.header, cv.workspace, shell.file. Widgets/actions are
    mounted only for the active context; drafts survive a reversible switch.
    """
    parent: Any

    def add_widget(self, widget: Any, *, slot: str = "cv.workspace") -> None: ...
    def add_action(self, action: Any, *, slot: str = "shell.file") -> None: ...
    def image_snapshot(self) -> ImageSnapshot: ...
    def service(self, name: str) -> Any: ...
    def describe(self) -> dict: ...
    def require_active(self) -> None: ...
    def own_lifecycle(self, handle: PluginHandle) -> None: ...


class ProjectTargetPort(Protocol):
    """Scoped GUI-thread service returned by host.service('project.target')."""
    def location(self) -> tuple[str, str]: ...
    def project_identity(self) -> str: ...
    def current(self) -> dict: ...
    def describe(self) -> dict: ...
    def select(self, selection: dict) -> dict: ...
    def prepare(self) -> bool: ...
    def open_code(self) -> bool: ...
    def open_package(self, path: str) -> Any: ...


class SelectorAuthoringPort(Protocol):
    """Scoped canonical-source region authoring; preview never changes markup.

    capture returns detached read-only full-source BGR ndarray in image; all
    remaining fields are JSON metadata. Keep the returned service instance
    until apply/discard: tokens belong to it.
    Region boxes use x/y/width/height in original source pixels. A preview must
    be shown to the user before their explicit apply action.
    """
    def capture(self) -> dict: ...
    def is_current(self, snapshot_id: str) -> bool: ...
    def preview_regions(self, snapshot_id: str, regions: list[dict]) -> dict: ...
    def apply_regions(self, token: str) -> dict: ...
    def discard(self, token: str) -> None: ...


class CVAuthoringPort(Protocol):
    """Scoped linear draft authoring; applying/publishing never executes CV.

    preview_pipeline accepts a serialized pipeline or {steps: [...], metadata:
    {...}}. Step rows contain id, type and optional enabled/params. The active
    engine mode supplies cv_mode for the compact form. Tokens are one-use and
    belong to the returned service instance. Apply activates the linear draft
    (processing_mode='pipeline_linear') without running it. Run remains an
    owner UI action.
    """
    def catalog(self) -> tuple[dict, ...]: ...
    def pipeline(self) -> dict: ...
    def preview_pipeline(self, payload: dict) -> dict: ...
    def apply_pipeline(self, token: str) -> dict: ...
    def publish_pipeline(self, name: str, *, overwrite: bool = False) -> dict: ...
    def discard(self, token: str) -> None: ...


class CVResultsPort(Protocol):
    """Read-only final active CV publication, scoped to this GUI host.

    snapshot returns detached read-only uint8 request image (BGR/gray/BGRA),
    bounded copied contour polygons and OpenCV pixel bounding boxes in that
    image's base_roi_px, plus exact job/result/input/source/recipe revisions.
    No processing, filtering or canonical mutation occurs. Unavailable, stale,
    busy, disposed and oversized results raise explicit errors. is_current
    revalidates the live scope and publication; it never acquires a new image.
    """
    def snapshot(self) -> dict: ...
    def is_current(self, snapshot_id: str) -> bool: ...


@dataclass(frozen=True)
class PluginSpec:
    id: str
    mode: str
    title: str
    context: str = "default"
    translation_context: str = "ModePlugins"
    api_version: int = API_VERSION
    experimental: bool = False
    selectable: bool = True
    unavailable_reason: str = ""
    surface_id: str = ""
    policy: ProcessingPolicy = field(default_factory=ProcessingPolicy)
    install: Callable[[ExtensionHost], PluginHandle] | None = None
    cv_profile: Mapping[str, Any] = field(default_factory=dict)
    selector_profile: Mapping[str, Any] = field(default_factory=dict)
    agent_provider: Callable[[], Any] | None = None
    temporal_providers: Callable[[Any], None] | None = None
    platforms: tuple[PlatformSpec, ...] = ()
    default_platform: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return self.mode, self.context
