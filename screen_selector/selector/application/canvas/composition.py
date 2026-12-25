"""Explicit composition root for the required selector Canvas subsystem."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Callable

from screen_selector.selector.application.canvas.workspace.active_view_binding import (
    CanvasActiveViewBinding,
)
from screen_selector.selector.application.canvas.interaction.router import (
    CanvasInteractionRouter,
)
from screen_selector.selector.application.canvas.interaction.session import (
    CanvasInteractionSession,
)
from screen_selector.selector.application.canvas.workspace.layer_controller import (
    CanvasLayerController,
)
from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (
    CanvasPixelSourceResolver,
)
from screen_selector.selector.application.canvas.presentations.controller import (
    CanvasPresentationController,
)
from screen_selector.selector.application.canvas.presentations.project_artifact_material_loader import (
    ProjectCanvasArtifactMaterialLoader,
)
from screen_selector.selector.application.canvas.workspace.viewport_link_controller import (
    CanvasViewportLinkController,
)
from screen_selector.selector.application.undo.canvas_project_participants import (
    install_canvas_project_participant_registry,
)
from screen_selector.selector.application.undo.canvas_project_state import (
    CANVAS_LAYER_PARTICIPANT_ID,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CanvasCapabilityIssue:
    capability: str
    code: str
    message: str
    exception_type: str = ""


class CanvasSubsystemStartupError(RuntimeError):
    """Typed failure raised when a required composition step cannot complete."""

    def __init__(self, step: str, cause: BaseException) -> None:
        self.step = str(step or "unknown")
        self.code = f"canvas_required_wiring_failed.{self.step}"
        self.cause = cause
        super().__init__(f"Required Canvas wiring failed at {self.step}: {cause}")


@dataclass(slots=True)
class CanvasSubsystem:
    projection_hub: object
    viewport_links: object
    presentation_controller: object
    pixel_source_resolver: object
    active_view_binding: CanvasActiveViewBinding
    interaction_session: CanvasInteractionSession
    interaction_router: CanvasInteractionRouter
    layer_controller: object
    _capability_issues: list[CanvasCapabilityIssue] = field(default_factory=list)

    @property
    def capability_issues(self) -> tuple[CanvasCapabilityIssue, ...]:
        return tuple(self._capability_issues)

    def report_capability_failure(
        self,
        capability: str,
        error: BaseException,
        *,
        code: str = "canvas_optional_capability_unavailable",
    ) -> CanvasCapabilityIssue:
        normalized = str(capability or "unknown").strip() or "unknown"
        issue = CanvasCapabilityIssue(
            capability=normalized,
            code=str(code or "canvas_optional_capability_unavailable"),
            message=str(error) or type(error).__name__,
            exception_type=type(error).__name__,
        )
        self._capability_issues.append(issue)
        logger.error(
            "Canvas capability unavailable: capability=%s code=%s error_type=%s message=%s",
            issue.capability,
            issue.code,
            issue.exception_type,
            issue.message,
        )
        return issue


class CanvasSubsystemFactory:
    """Construct required Canvas collaborators in one validated order.

    Constructor injection is intentionally supported so composition and
    fault-path tests do not need the application window or optional runtimes.
    """

    def __init__(
        self,
        *,
        viewport_links_factory: Callable[..., object] = CanvasViewportLinkController,
        presentation_factory: Callable[..., object] = CanvasPresentationController,
        pixel_source_factory: Callable[..., object] = CanvasPixelSourceResolver,
        active_binding_factory: Callable[..., object] = CanvasActiveViewBinding,
        interaction_session_factory: Callable[..., object] = CanvasInteractionSession,
        interaction_router_factory: Callable[..., object] = CanvasInteractionRouter,
        layer_controller_factory: Callable[..., object] = CanvasLayerController,
    ) -> None:
        self._viewport_links_factory = viewport_links_factory
        self._presentation_factory = presentation_factory
        self._pixel_source_factory = pixel_source_factory
        self._active_binding_factory = active_binding_factory
        self._interaction_session_factory = interaction_session_factory
        self._interaction_router_factory = interaction_router_factory
        self._layer_controller_factory = layer_controller_factory

    def create(
        self,
        *,
        host,
        canvas_controller,
        workspace,
        primary_pane,
        pane_factory,
        view_transform,
        parent=None,
    ) -> CanvasSubsystem:
        self._validate_ports(
            host=host,
            canvas_controller=canvas_controller,
            workspace=workspace,
            primary_pane=primary_pane,
            pane_factory=pane_factory,
            view_transform=view_transform,
        )
        projection_hub = canvas_controller.projection_hub
        step = "projection_lifecycle"
        try:
            projection_hub.register_pane(
                primary_pane.pane_id,
                primary_pane.canvas_view,
                visibility_owner=primary_pane,
                read_only=bool(getattr(primary_pane, "read_only", False)),
            )

            def attach_pane(pane) -> None:
                projection_hub.register_pane(
                    pane.pane_id,
                    pane.canvas_view,
                    visibility_owner=pane,
                    read_only=bool(getattr(pane, "read_only", False)),
                    initialize_hidden=True,
                )

            workspace.set_pane_factory(pane_factory)
            workspace.set_pane_lifecycle(
                attach=attach_pane,
                detach=projection_hub.unregister_pane,
            )

            step = "viewport_links"
            viewport_links = self._viewport_links_factory(
                workspace=workspace,
                projection_hub=projection_hub,
                parent=parent,
            )
            step = "presentations"
            presentation_controller = self._presentation_factory(
                canvas_controller=canvas_controller,
                workspace=workspace,
                parent=parent,
            )
            project_loader_setter = getattr(
                presentation_controller,
                "set_project_artifact_loader",
                None,
            )
            if callable(project_loader_setter):
                project_loader_setter(
                    ProjectCanvasArtifactMaterialLoader(
                        lambda: getattr(
                            canvas_controller,
                            "current_project_file_path",
                            None,
                        )
                    )
                )
            step = "pixel_sources"
            pixel_source_resolver = self._pixel_source_factory(
                source_provider=lambda: canvas_controller.image_source,
                frame_provider=presentation_controller.frame,
                revision_provider=lambda: (
                    canvas_controller.source_revision,
                    canvas_controller.context_revision,
                ),
            )
            step = "active_view"
            active_view_binding = self._active_binding_factory(
                canvas_controller=canvas_controller,
                workspace=workspace,
                main_window=host,
                view_transform=view_transform,
                projection_hub=projection_hub,
                presentation_controller=presentation_controller,
                parent=parent,
            )
            step = "interaction_session"
            interaction_session = self._interaction_session_factory(
                canvas_controller=canvas_controller,
                workspace=workspace,
                active_view_binding=active_view_binding,
                image_analysis_provider=lambda: getattr(
                    host,
                    "image_analysis_controller",
                    None,
                ),
                parent=parent,
            )
            canvas_controller.interaction_session = interaction_session
            interaction_setter = getattr(
                presentation_controller,
                "set_interaction_session",
                None,
            )
            if callable(interaction_setter):
                interaction_setter(interaction_session)
            step = "interaction_router"
            interaction_router = self._interaction_router_factory(
                canvas_controller=canvas_controller,
                workspace=workspace,
                active_view_binding=active_view_binding,
                interaction_session=interaction_session,
                main_window=host,
                view_transform=view_transform,
                parent=parent,
            )
            step = "layers"
            layer_controller = self._layer_controller_factory(
                canvas_view=primary_pane.canvas_view,
                canvas_controller=canvas_controller,
                projection_hub=projection_hub,
                parent=parent,
            )
            layer_controller.project_state_changed.connect(
                canvas_controller.mark_canvas_layer_state_changed
            )
            canvas_controller.canvas_layer_controller = layer_controller
            workspace.fit_all_requested.connect(viewport_links.fit_all)
            workspace.reset_requested.connect(
                self._reset_handler(host, presentation_controller)
            )
            participant_registry = install_canvas_project_participant_registry(
                canvas_controller
            )
            participant_registry.register(
                CANVAS_LAYER_PARTICIPANT_ID,
                capture=layer_controller.project_state,
                restore=layer_controller.restore_project_state,
                owner=layer_controller,
            )
        except Exception as exc:
            raise CanvasSubsystemStartupError(step, exc) from exc

        subsystem = CanvasSubsystem(
            projection_hub=projection_hub,
            viewport_links=viewport_links,
            presentation_controller=presentation_controller,
            pixel_source_resolver=pixel_source_resolver,
            active_view_binding=active_view_binding,
            interaction_session=interaction_session,
            interaction_router=interaction_router,
            layer_controller=layer_controller,
        )
        # Tools created with CanvasController before this composition root is
        # assembled must still consume the one shared pixel-policy owner.
        canvas_controller.canvas_pixel_source_resolver = pixel_source_resolver
        dependent_failed = getattr(active_view_binding, "dependent_failed", None)
        if dependent_failed is not None:

            def report_dependent_failure(
                dependent_name: str,
                pane_id: str,
                failure_code: str,
            ) -> None:
                error = RuntimeError(
                    f"Canvas dependent {dependent_name!r} failed for pane {pane_id!r}"
                )
                subsystem.report_capability_failure(
                    dependent_name,
                    error,
                    code=str(failure_code or "active_view_bind_failed"),
                )
                host.canvas_capability_issues = subsystem.capability_issues

            dependent_failed.connect(report_dependent_failure)
        return subsystem

    @staticmethod
    def _reset_handler(host, presentation_controller):
        def reset_canvas_to_source() -> None:
            reset = getattr(presentation_controller, "reset_to_source", None)
            if not callable(reset):
                raise RuntimeError(
                    "Canvas presentation controller has no Reset command."
                )
            result = reset()
            if bool(getattr(result, "ok", False)):
                return
            issues = tuple(getattr(result, "issues", ()) or ())
            issue = issues[0] if issues else None
            code = str(getattr(issue, "code", "canvas_reset_failed"))
            message = str(
                getattr(issue, "message", "Canvas reset could not be completed.")
            )
            logger.warning(
                "Canvas reset command failed: code=%s context=%s",
                code,
                dict(getattr(issue, "context", {}) or {}),
            )
            show_status = getattr(host, "update_status_bar", None)
            if callable(show_status):
                show_status(message)

        return reset_canvas_to_source

    @staticmethod
    def _validate_ports(
        *,
        host,
        canvas_controller,
        workspace,
        primary_pane,
        pane_factory,
        view_transform,
    ) -> None:
        required = {
            "host": host,
            "canvas_controller": canvas_controller,
            "workspace": workspace,
            "primary_pane": primary_pane,
            "view_transform": view_transform,
        }
        missing = tuple(name for name, value in required.items() if value is None)
        if missing:
            raise ValueError("Missing Canvas composition ports: " + ", ".join(missing))
        if not callable(pane_factory):
            raise TypeError("Canvas pane_factory must be callable")
        if getattr(canvas_controller, "projection_hub", None) is None:
            raise TypeError("Canvas controller must expose projection_hub")
        for method_name in (
            "set_pane_factory",
            "set_pane_lifecycle",
        ):
            if not callable(getattr(workspace, method_name, None)):
                raise TypeError(f"Canvas workspace must expose {method_name}()")
