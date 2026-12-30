"""Helper functions for assembling the sections of MainWindow."""

from __future__ import annotations

from ui_common import notifications

import logging
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QWidget

from screen_selector.selector.application.capture_bridge import CaptureBridge
from screen_selector.selector.application.frame_bound_image_series_index_service import (
    FrameBoundImageSeriesIndexService,
)
from screen_selector.selector.application.frame_bound_series_capture_controller import (
    FrameBoundSeriesCaptureController,
)
from screen_selector.selector.application.project_actions import ProjectActions
from screen_selector.selector.application.selection_coordinator import (
    SelectionCoordinator,
)
from screen_selector.selector.application.canvas.composition import (CanvasSubsystemFactory)
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import (
    CanvasDuplicateSettingsController,
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)
from screen_selector.selector.ui.canvas.workspace.object_display_button import (
    CanvasObjectDisplayButton,
)
from screen_selector.selector.ui.info_panel import InfoPanelController
from screen_selector.selector.ui.shell.dock_builder import DockBuilder
from screen_selector.selector.ui.shell.menu_builder import MenuBuilder
from screen_selector.selector.ui.shell.window_mode_manager import WindowModeManager
from screen_selector.selector.ui.shell.window_state import load_window_state
from screen_selector.selector.ui.tools.panel import ToolsPanel
from screen_selector.selector.ui.view_transform_controller import (
    ViewTransformController,
)
from screen_selector.selector.domain.magnifier_zoom import (
    MAGNIFIER_ENABLED_DEFAULT,
    MAGNIFIER_RELATIVE_ZOOM_DEFAULT,
    MAGNIFIER_STATIC_ZOOM_DEFAULT,
    MAGNIFIER_STATIC_ZOOM_ENABLED_DEFAULT,
    MagnifierZoomSettings,
)

logger = logging.getLogger(__name__)


def _record_canvas_capability_failure(
    main_window,
    capability: str,
    error: BaseException,
) -> None:
    subsystem = getattr(main_window, "canvas_subsystem", None)
    reporter = getattr(subsystem, "report_capability_failure", None)
    if callable(reporter):
        reporter(capability, error)
        main_window.canvas_capability_issues = subsystem.capability_issues


def _show_canvas_command_issue(main_window, issue: object) -> None:
    code = str(getattr(issue, "code", "canvas_operation_failed") or "")
    message = str(getattr(issue, "message", code) or code)
    context = dict(getattr(issue, "context", {}) or {})
    logger.warning(
        "Canvas command issue shown: code=%s context=%s",
        code,
        context,
    )
    authoring_status = getattr(main_window, "canvas_authoring_status", None)
    if authoring_status is not None:
        authoring_status.show_command_issue(message)
    status = getattr(main_window, "statusBar", None)
    if callable(status):
        status().showMessage(message)


def _show_feature_asset_repair_error(main_window, message: object) -> None:
    text = str(
        message
        or QCoreApplication.translate(
            "SelectorMainWindowSetup",
            "Не удалось пересохранить артефакты признака.",
        )
    )
    logger.error("Feature asset repair failed: %s", message or "Could not save the feature assets again")
    notifications.warning(
        main_window,
        QCoreApplication.translate(
            "SelectorMainWindowSetup",
            "Артефакты признака не пересохранены",
        ),
        text,
    )
    status = getattr(main_window, "statusBar", None)
    if callable(status):
        status().showMessage(text, 5000)


def _show_source_image_repair_error(main_window, message: object) -> None:
    text = str(
        message
        or QCoreApplication.translate(
            "SelectorMainWindowSetup",
            "Не удалось восстановить исходные изображения проекта.",
        )
    )
    logger.error("Source image repair failed: %s", message or "Could not restore the project source images")
    notifications.warning(
        main_window,
        QCoreApplication.translate(
            "SelectorMainWindowSetup",
            "Исходные изображения не восстановлены",
        ),
        text,
    )
    status = getattr(main_window, "statusBar", None)
    if callable(status):
        status().showMessage(text, 5000)


def _suppress_project_dirty_bridge(main_window):
    """Return a scope for UI refresh signals owned by a project command."""

    service = getattr(main_window, "project_undo_service", None)
    suppress = getattr(service, "suppress_external_dirty", None)
    return suppress() if callable(suppress) else nullcontext()


def _apply_magnifier_settings_to_panel(
    main_window, mode: str, grid: bool, crosshair: bool, frames: bool
) -> None:
    """Apply magnifier settings from ToolsPanel spoiler to ImageInspectionPanel."""
    panel = getattr(main_window, "image_inspection_panel", None)
    if panel is None:
        return
    try:
        panel.magnifier_view.set_mode(mode)
        panel.magnifier_view.set_grid_enabled(grid)
        panel.magnifier_view.set_crosshair_enabled(crosshair)
        panel.magnifier_view.set_frames_enabled(frames)
    except Exception:
        logger.exception("Failed to apply magnifier settings to inspection panel")
        raise


def _magnifier_enabled_setting(main_window) -> bool:
    return bool(
        main_window.settings_manager.get_setting(
            "magnifier.enabled",
            default=MAGNIFIER_ENABLED_DEFAULT,
            expected_type=bool,
        )
    )


def _magnifier_zoom_settings(main_window) -> MagnifierZoomSettings:
    manager = main_window.settings_manager
    return MagnifierZoomSettings(
        relative_zoom=manager.get_setting(
            "magnifier.relative_zoom",
            default=MAGNIFIER_RELATIVE_ZOOM_DEFAULT,
            expected_type=float,
        ),
        static_zoom_enabled=manager.get_setting(
            "magnifier.static_zoom_enabled",
            default=MAGNIFIER_STATIC_ZOOM_ENABLED_DEFAULT,
            expected_type=bool,
        ),
        static_zoom_factor=manager.get_setting(
            "magnifier.static_zoom_factor",
            default=MAGNIFIER_STATIC_ZOOM_DEFAULT,
            expected_type=float,
        ),
    )


def _restore_magnifier_visibility_from_settings(main_window) -> None:
    if not _magnifier_enabled_setting(main_window):
        return
    canvas = getattr(main_window, "canvas_controller", None)
    if canvas is None or getattr(canvas, "image_source", None) is None:
        logger.debug(
            "Magnifier visibility restore deferred until a canvas source image is available"
        )
        return
    ui_manager = getattr(main_window, "ui_manager", None)
    toggler = getattr(ui_manager, "toggle_magnifier", None)
    if not callable(toggler):
        logger.error("Cannot restore magnifier visibility: UIManager unavailable")
        return
    toggler(True, persist=False)


def setup_tools_panel(main_window) -> None:
    """Creates ToolsPanel and connects its main actions."""
    from screen_selector.local_state_service import SelectorLocalStateService

    main_window.tools_panel = ToolsPanel(
        main_window,
        translation_manager=main_window.translation_manager,
        settings_manager=main_window.settings_manager,
        local_state_service=SelectorLocalStateService(),
    )
    main_window.tools_panel.mode_changed.connect(
        lambda _mode: main_window.canvas_controller.set_document_tool_handler(None)
    )
    main_window.tools_panel.mode_changed.connect(main_window.set_mode)
    main_window.tools_panel.delete_requested.connect(
        main_window.action_handler.handle_delete_selected_element
    )
    main_window.tools_panel.new_project_requested.connect(
        main_window.action_handler.initiate_new_project
    )
    main_window.tools_panel.clear_project_requested.connect(
        main_window.action_handler.clear_current_project
    )
    main_window.tools_panel.update_background_requested.connect(
        main_window.action_handler.capture_screenshot
    )
    main_window.tools_panel.save_requested.connect(
        main_window.action_handler.save_elements
    )
    main_window.tools_panel.save_profile_settings_requested.connect(
        main_window.action_handler.open_save_settings
    )
    main_window.tools_panel.open_result_requested.connect(
        main_window.action_handler.open_result
    )
    main_window.tools_panel.open_code_tool_requested.connect(
        main_window.action_handler.open_code_tool
    )
    main_window.tools_panel.save_only_requested.connect(main_window.action_handler.save_only)
    main_window.tools_panel.recording_codegen_requested.connect(
        main_window.action_handler.open_recording_codegen
    )
    main_window.tools_panel.load_requested.connect(main_window.open_project)
    main_window.tools_panel.project_open_menu_requested.connect(
        main_window.action_handler.refresh_project_open_menu)
    main_window.tools_panel.open_project_file_requested.connect(
        main_window.action_handler.open_project_file)
    main_window.tools_panel.open_project_path_requested.connect(
        main_window.action_handler.open_project_path)
    main_window.tools_panel.browse_projects_requested.connect(
        main_window.action_handler.browse_projects)
    main_window.tools_panel.current_project_requested.connect(
        main_window.action_handler.open_current_project_folder
    )
    main_window.project_state.changed.connect(main_window.tools_panel.set_project_state)
    main_window.project_state.changed.connect(
        lambda _state: main_window.refresh_window_title()
    )
    main_window.tools_panel.project_state_hovered.connect(
        main_window.project_state.refresh_soon
    )

    if main_window.on_settings_requested_callback:
        main_window.tools_panel.settings_requested.connect(
            main_window.on_settings_requested_callback
        )
    else:
        main_window.tools_panel.settings_requested.connect(
            main_window.show_selector_settings_dialog
        )

    main_window.tools_panel.voice_annotation_requested.connect(
        main_window._start_voice_annotation_safe
    )
    main_window.tools_panel.agent_voice_task_requested.connect(
        main_window._start_agent_voice_task_safe
    )
    try:
        from ui_common.agent_ui_hooks import agent_ui_hooks

        hooks = agent_ui_hooks()
        hooks.install_selector_shortcut(main_window)
        hooks.install_selector_proactive_popup(main_window)
    except Exception:
        logger.exception("agent.selector_install_failed")
    main_window.tools_panel.semantic_review_confirm_requested.connect(
        main_window._confirm_semantic_review_safe
    )
    main_window.tools_panel.semantic_review_reject_requested.connect(
        main_window._reject_semantic_review_safe
    )
    main_window.tools_panel.magnifier_toggle_requested.connect(
        main_window.ui_manager.toggle_magnifier
    )
    main_window.tools_panel.magnifier_settings_changed.connect(
        lambda mode, grid, cross, frames: _apply_magnifier_settings_to_panel(
            main_window, mode, grid, cross, frames
        )
    )
    main_window.tools_panel.zoom_in_requested.connect(main_window.zoom_in)
    main_window.tools_panel.zoom_out_requested.connect(main_window.zoom_out)
    main_window.tools_panel.reset_zoom_requested.connect(main_window.reset_zoom)
    main_window.tools_panel.fit_zoom_requested.connect(main_window.fit_zoom)

    try:
        main_window.action_handler.refresh_save_profile_ui()
    except Exception:
        logger.exception("Failed to draw the save profile summary in ToolsPanel")


def setup_canvas_area(main_window) -> None:
    """Creates Canvas, the view controller and the project actions."""
    from screen_selector.selector.ui.canvas.cursor_hints import (
        read_cursor_hints_enabled,
    )

    cursor_hints_enabled = read_cursor_hints_enabled(main_window.settings_manager)
    main_window.canvas_view = CanvasWidgetView(parent=main_window)
    main_window.canvas_view.set_cursor_hints_enabled(cursor_hints_enabled)
    main_window.canvas_controller = CanvasController(
        view=main_window.canvas_view,
        graph_manager=main_window.selection_manager,
        selection_manager=main_window.selection_manager,
        elements_cache=main_window.selection_manager.elements,
        main_window_logic=main_window,
        auto_save_base_dir=main_window.auto_save_base_dir,
        default_projects_dir=main_window.action_handler.default_save_dir,
        parent=main_window,
    )
    main_window.tools_panel.tool_activation_guard = (
        main_window.canvas_controller.can_switch_tool
    )
    main_window.tools_panel.click_create_applier = (
        main_window.canvas_controller.set_click_create
    )
    main_window.canvas_controller.mode_changed.connect(
        main_window.tools_panel.set_current_mode_display
    )
    main_window.tools_panel.magnetic_lasso_options_changed.connect(
        main_window.canvas_controller.set_magnetic_lasso_options
    )
    main_window.tools_panel.relation_type_changed.connect(
        main_window.canvas_controller.set_relation_type
    )
    main_window.tools_panel.creation_spec_changed.connect(
        main_window.canvas_controller.set_universal_creation_spec
    )
    main_window.canvas_controller.set_universal_creation_spec(
        main_window.tools_panel.current_creation_spec()
    )
    main_window.canvas_controller.set_magnetic_lasso_options(
        *main_window.tools_panel.magnetic_lasso_options()
    )
    main_window.canvas_controller.set_relation_type(
        main_window.tools_panel.relation_type()
    )
    from screen_selector.selector.ui.authoring.frames.tool_controls import CanvasToolOptionsAdapter
    main_window.tools_panel.canvas_tools_adapter = CanvasToolOptionsAdapter(main_window)

    main_window.scroll_area = QScrollArea()
    main_window.scroll_area.setWidget(main_window.canvas_view)
    main_window.scroll_area.setWidgetResizable(False)
    main_window.canvas_controller.update_view()

    primary_pane = CanvasPaneWidget(
        pane_id="primary",
        canvas_view=main_window.canvas_view,
        scroll_area=main_window.scroll_area,
        read_only=False,
        linked=True,
        label=QCoreApplication.translate("CanvasWorkspaceWidget", "View A"),
    )
    main_window.canvas_workspace = CanvasWorkspaceWidget(
        primary_pane=primary_pane,
        parent=main_window,
    )
    main_window.canvas_object_display_button = CanvasObjectDisplayButton(
        main_window.canvas_controller,
        shortcut_host=main_window,
        parent=main_window.canvas_workspace.controls_widget,
    )
    main_window.canvas_workspace.controls_widget.layout().addWidget(
        main_window.canvas_object_display_button
    )
    main_window.canvas_workspace.command_failed.connect(
        lambda issue: _show_canvas_command_issue(main_window, issue)
    )
    mode_action = next(
        (
            action
            for action in main_window.program_mode_toolbar.actions()
            if main_window.program_mode_toolbar.widgetForAction(action)
            is main_window.program_mode_combo
        ),
        None,
    )
    if mode_action is None:
        main_window.canvas_workspace_controls_action = (
            main_window.program_mode_toolbar.addWidget(
                main_window.canvas_workspace.controls_widget
            )
        )
    else:
        main_window.canvas_workspace_controls_action = (
            main_window.program_mode_toolbar.insertWidget(
                mode_action,
                main_window.canvas_workspace.controls_widget,
            )
        )
    projection_hub = main_window.canvas_controller.projection_hub

    def create_replica_pane(pane_id: str, label: str) -> CanvasPaneWidget:
        replica_view = CanvasWidgetView()
        replica_view.set_cursor_hints_enabled(
            read_cursor_hints_enabled(main_window.settings_manager)
        )
        replica_view.set_selection_style(main_window.canvas_view.selection_style())
        replica_scroll = QScrollArea()
        replica_scroll.setWidget(replica_view)
        replica_scroll.setWidgetResizable(False)
        replica_pane = CanvasPaneWidget(
            pane_id=pane_id,
            canvas_view=replica_view,
            scroll_area=replica_scroll,
            read_only=False,
            linked=True,
            label=label,
        )
        return replica_pane

    main_window.view_transform = ViewTransformController(
        main_window,
        main_window.canvas_view,
        main_window.scroll_area,
        main_window.zoom_manager,
    )
    main_window.canvas_subsystem = CanvasSubsystemFactory().create(
        host=main_window,
        canvas_controller=main_window.canvas_controller,
        workspace=main_window.canvas_workspace,
        primary_pane=primary_pane,
        pane_factory=create_replica_pane,
        view_transform=main_window.view_transform,
        parent=main_window,
    )
    main_window.canvas_capability_issues = ()
    main_window.canvas_viewport_links = main_window.canvas_subsystem.viewport_links
    main_window.canvas_presentation_controller = (
        main_window.canvas_subsystem.presentation_controller
    )
    main_window.canvas_pixel_source_resolver = (
        main_window.canvas_subsystem.pixel_source_resolver
    )
    main_window.canvas_active_view_binding = (
        main_window.canvas_subsystem.active_view_binding
    )
    main_window.canvas_interaction_session = (
        main_window.canvas_subsystem.interaction_session
    )
    main_window.canvas_interaction_router = (
        main_window.canvas_subsystem.interaction_router
    )
    main_window.project_actions = ProjectActions(
        main_window,
        main_window.canvas_controller,
    )
    main_window.capture_bridge = CaptureBridge(main_window)

    if hasattr(main_window.canvas_controller, "voice_annotation_requested_on_canvas"):
        main_window.canvas_controller.voice_annotation_requested_on_canvas.connect(
            main_window.on_voice_annotation_requested_on_canvas
        )
    else:
        logger.warning(
            "CanvasController has no voice_annotation_requested_on_canvas signal"
        )

    voice_handler = getattr(main_window, "voice_annotation_handler", None)
    if voice_handler is not None:
        creation_started = getattr(
            main_window.canvas_controller,
            "element_creation_started",
            None,
        )
        prewarm = getattr(voice_handler, "prewarm_for_selection", None)
        if creation_started is not None and callable(prewarm):
            creation_started.connect(prewarm)

        creation_finished = getattr(
            main_window.canvas_controller,
            "element_creation_finished",
            None,
        )
        finish_prewarm = getattr(
            voice_handler,
            "finish_selection_prewarm",
            None,
        )
        if creation_finished is not None and callable(finish_prewarm):
            creation_finished.connect(finish_prewarm)

    try:
        from screen_selector.selector.application.image_analysis_controller import ImageAnalysisController
        from screen_selector.selector.ui.image_inspection.analysis_widget import ImageAnalysisWidget

        main_window.image_analysis_controller = ImageAnalysisController(
            canvas_view=main_window.canvas_view,
            projection_hub=projection_hub,
            presentation_controller=main_window.canvas_presentation_controller,
            pixel_source_resolver=main_window.canvas_pixel_source_resolver,
            parent=main_window,
        )
        main_window.canvas_active_view_binding.register_dependent(
            "image_analysis",
            lambda context, controller=main_window.image_analysis_controller: (
                controller.bind_canvas_view(context.view, context.pane_id)
            ),
        )
        main_window.image_analysis_widget = ImageAnalysisWidget(parent=main_window)

        from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler
        from screen_selector.selector.application.presentation_processing_controller import (
            PresentationProcessingController,
        )
        from screen_selector.selector.ui.image_inspection.presentation_processing_stack import (
            PresentationProcessingStack,
        )

        main_window.cv_execution_scheduler = CVExecutionScheduler(parent=main_window)
        main_window.presentation_processing_controller = (
            PresentationProcessingController(
                canvas_controller=main_window.canvas_controller,
                presentation_controller=main_window.canvas_presentation_controller,
                parent=main_window,
            )
        )
        from screen_selector.selector.application.canvas.presentations.roi_source_router import (CanvasRoiSourceRouter)

        main_window.canvas_roi_source_router = CanvasRoiSourceRouter(
            main_window=main_window,
            workspace=main_window.canvas_workspace,
            presentation_controller=main_window.canvas_presentation_controller,
            pixel_source_resolver=main_window.canvas_pixel_source_resolver,
            parent=main_window,
        )
        main_window.presentation_processing_stack = PresentationProcessingStack(
            main_window=main_window,
            workspace=main_window.canvas_workspace,
            presentation_controller=main_window.canvas_presentation_controller,
            processing_controller=main_window.presentation_processing_controller,
            scheduler=main_window.cv_execution_scheduler,
            parent=main_window,
        )
        main_window.presentation_processing_stack.hide()
        main_window.canvas_duplicate_settings_controller = (
            CanvasDuplicateSettingsController(
                main_window=main_window,
                workspace=main_window.canvas_workspace,
                presentation_controller=main_window.canvas_presentation_controller,
                processing_widget=main_window.presentation_processing_stack,
                parent=main_window,
            )
        )

        main_window.image_analysis_widget.display_transform_changed.connect(
            main_window.image_analysis_controller.request_display_transform
        )
        main_window.image_analysis_controller.display_state_changed.connect(
            main_window.image_analysis_widget.set_display_transform
        )
        main_window.image_analysis_controller.analysis_source_changed.connect(
            main_window.image_analysis_widget.set_source_resolution
        )
        main_window.image_analysis_widget.profile_mode_toggled.connect(
            main_window.image_analysis_controller.set_profile_mode
        )
        main_window.image_analysis_controller.profile_mode_changed.connect(
            main_window.image_analysis_widget.set_profile_mode
        )
        main_window.image_analysis_controller.profile_changed.connect(
            main_window.image_analysis_widget.set_profile
        )
        main_window.image_analysis_widget.profile_copy_requested.connect(
            main_window.image_analysis_controller.copy_current_profile
        )
        main_window.image_analysis_widget.profile_export_requested.connect(
            main_window.image_analysis_controller.export_current_profile
        )
        main_window.image_analysis_controller.measurements_changed.connect(
            main_window.image_analysis_widget.set_measurements
        )
        main_window.image_analysis_widget.measurement_selected.connect(
            main_window.image_analysis_controller.select_measurement
        )
        main_window.image_analysis_widget.measurement_delete_requested.connect(
            main_window.image_analysis_controller.delete_selected_measurement
        )
        main_window.image_analysis_widget.measurement_undo_requested.connect(
            main_window._move_measurement_history_previous
        )
        main_window.image_analysis_widget.measurement_redo_requested.connect(
            main_window._move_measurement_history_next
        )
        main_window.image_analysis_controller.undo_state_changed.connect(
            main_window.image_analysis_widget.set_measurement_undo_state
        )
        main_window.image_analysis_controller.history_context_changed.connect(
            main_window._register_measurement_history
        )
        main_window._register_measurement_history()

        from screen_selector.cv.inspection import (
            InspectionPluginRegistry,
            InspectionRequest,
            ComponentEvidenceInspector,
            RegistrationEvidenceInspector,
            StabilizationEvidenceInspector,
            component_evidence_descriptor,
            component_evidence_overlay,
            registration_evidence_descriptor,
            stabilization_evidence_descriptor,
        )
        from screen_selector.cv.inspection.adapters import (
            CanvasPresentationInspectionAdapter,
            canvas_presentation_evidence_descriptor,
        )

        main_window.cv_inspection_registry = InspectionPluginRegistry()
        inspection_adapter = CanvasPresentationInspectionAdapter(
            source_provider=lambda: main_window.canvas_controller.image_source,
            frame_provider=main_window.canvas_presentation_controller.frame,
            pixel_source_resolver=main_window.canvas_pixel_source_resolver,
        )
        main_window.cv_inspection_registry.register(
            canvas_presentation_evidence_descriptor(),
            inspection_adapter,
        )
        def registration_evidence_provider(presentation_id: str):
            controller = main_window.canvas_presentation_controller
            spec = controller.spec(presentation_id)
            if spec is None:
                return None
            frame = controller.frame(presentation_id)
            return {
                **dict(spec.provenance),
                "_source_revision": spec.source_revision,
                "_context_revision": spec.context_revision,
                "_presentation_status": str(
                    getattr(getattr(frame, "status", None), "value", "unavailable")
                ),
            }

        main_window.cv_inspection_registry.register(
            registration_evidence_descriptor(),
            RegistrationEvidenceInspector(registration_evidence_provider),
        )
        main_window.cv_inspection_registry.register(
            stabilization_evidence_descriptor(),
            StabilizationEvidenceInspector(registration_evidence_provider),
        )
        main_window.cv_inspection_registry.register(
            component_evidence_descriptor(),
            ComponentEvidenceInspector(registration_evidence_provider),
        )
        evidence = main_window.image_analysis_widget.compare_evidence_widget

        def publish_component_evidence_overlay(
            evidence_id: str = "",
        ) -> bool:
            previous_value = getattr(
                main_window,
                "_component_evidence_overlay_target",
                {},
            )
            previous = (
                dict(previous_value)
                if isinstance(previous_value, dict)
                else {}
            )
            if previous:
                projection_hub.clear_named_overlay(
                    "component_evidence",
                    scope="presentation",
                    source_revision=int(previous["source_revision"]),
                    context_revision=int(previous["context_revision"]),
                    presentation_id=str(previous["presentation_id"]),
                    material_revision=int(previous["material_revision"]),
                )
            main_window._component_evidence_overlay_target = {}
            report = evidence.component_report()
            selected = evidence.component_presentation_id()
            if report is None or not selected:
                return False
            frame = main_window.canvas_presentation_controller.frame(selected)
            if frame is None:
                return False
            overlay = component_evidence_overlay(
                report,
                selected_evidence_id=(
                    str(evidence_id or "")
                    or evidence.selected_component_evidence_id()
                ),
            )
            if not overlay:
                return False
            applied = projection_hub.publish_named_overlay(
                "component_evidence",
                overlay,
                scope="presentation",
                source_revision=frame.source_revision,
                context_revision=frame.context_revision,
                presentation_id=selected,
                material_revision=frame.material_revision,
            )
            if applied:
                main_window._component_evidence_overlay_target = {
                    "presentation_id": selected,
                    "source_revision": frame.source_revision,
                    "context_revision": frame.context_revision,
                    "material_revision": frame.material_revision,
                }
            return bool(applied)

        def refresh_evidence(*_args) -> None:
            controller = main_window.canvas_presentation_controller
            choices = tuple((spec.presentation_id, spec.label) for spec in controller.specs())
            pane_id = str(getattr(main_window, "active_canvas_pane_id", "primary"))
            selected = evidence.selected_presentation_id() or controller.assignment(pane_id)
            peer_id = str(evidence.peer_selector.currentData() or "")
            evidence.set_presentations(choices, selected, peer_id)
            frame = controller.frame(selected)
            if frame is None:
                evidence.set_report(
                    {
                        "plugin_id": "canvas.presentation",
                        "summary": {"status": "unavailable"},
                        "diagnostics": [
                            {
                                "code": "presentation_frame_unavailable",
                                "severity": "error",
                            }
                        ],
                    }
                )
                publish_component_evidence_overlay()
                return
            spec = controller.spec(selected)
            plugin_id = str(
                dict(getattr(spec, "provenance", {}) or {}).get(
                    "evidence_plugin_id", "canvas.presentation"
                )
            )
            if not main_window.cv_inspection_registry.has_plugin(plugin_id):
                plugin_id = "canvas.presentation"
            report = main_window.cv_inspection_registry.inspect(
                plugin_id,
                InspectionRequest(
                    presentation_id=selected,
                    source_revision=frame.source_revision,
                    context_revision=frame.context_revision,
                ),
            )
            peer_report = None
            peer_frame = controller.frame(peer_id) if peer_id and peer_id != selected else None
            if peer_frame is not None:
                peer_spec = controller.spec(peer_id)
                peer_plugin_id = str(
                    dict(getattr(peer_spec, "provenance", {}) or {}).get(
                        "evidence_plugin_id", "canvas.presentation"
                    )
                )
                if not main_window.cv_inspection_registry.has_plugin(peer_plugin_id):
                    peer_plugin_id = "canvas.presentation"
                peer_report = main_window.cv_inspection_registry.inspect(
                    peer_plugin_id,
                    InspectionRequest(
                        presentation_id=peer_id,
                        source_revision=peer_frame.source_revision,
                        context_revision=peer_frame.context_revision,
                    ),
                )
            evidence.set_pair_reports(report, peer_report)
            publish_component_evidence_overlay()

        from screen_selector.selector.ui.image_inspection.evidence_refresh import (
            EvidenceRefreshScheduler,
        )

        evidence_refresh = EvidenceRefreshScheduler(evidence, refresh_evidence)
        evidence.presentation_selected.connect(evidence_refresh.request)
        evidence.peer_selected.connect(evidence_refresh.request)
        evidence.refresh_requested.connect(evidence_refresh.request)
        evidence.fit_all_requested.connect(main_window.canvas_viewport_links.fit_all)
        evidence.component_selected.connect(publish_component_evidence_overlay)

        def select_component_from_overlay(
            evidence_id: str, _payload: object, _pane_id: str
        ) -> None:
            if evidence.select_component(evidence_id):
                publish_component_evidence_overlay(evidence_id)

        main_window.canvas_interaction_router.component_evidence_overlay_clicked.connect(
            select_component_from_overlay
        )

        def set_component_mask_opacity(amount: float) -> None:
            controller = main_window.canvas_presentation_controller
            selected_spec = controller.spec(evidence.component_presentation_id())
            if selected_spec is None:
                return
            mask_id = str(
                dict(selected_spec.provenance or {}).get(
                    "component_mask_presentation_id", ""
                )
            )
            mask_spec = controller.spec(mask_id)
            if mask_spec is None or mask_spec.kind.value != "mask_overlay":
                return
            options = dict(mask_spec.display_options)
            options["alpha"] = int(max(0.0, min(1.0, amount)) * 255)
            controller.update(
                replace(
                    mask_spec,
                    display_options=options,
                    content_revision=mask_spec.content_revision + 1,
                )
            )

        evidence.component_opacity_requested.connect(set_component_mask_opacity)

        def set_comparison_amount(amount: float) -> None:
            controller = main_window.canvas_presentation_controller
            spec = controller.spec(evidence.selected_presentation_id())
            if (
                spec is None
                or spec.kind.value != "pair_composite"
                or str(spec.display_options.get("mode") or "") != "flicker"
            ):
                return
            options = dict(spec.display_options)
            options["amount"] = float(amount)
            controller.update(
                replace(
                    spec,
                    display_options=options,
                    content_revision=spec.content_revision + 1,
                )
            )

        evidence.comparison_amount_requested.connect(set_comparison_amount)
        main_window.canvas_presentation_controller.presentation_registered.connect(evidence_refresh.request)
        main_window.canvas_presentation_controller.presentation_updated.connect(evidence_refresh.request)
        main_window.canvas_presentation_controller.frame_changed.connect(evidence_refresh.request)
        main_window.canvas_presentation_controller.assignment_changed.connect(evidence_refresh.request)
        workspace_committed = getattr(
            main_window.canvas_workspace,
            "workspace_committed",
            None,
        )
        if workspace_committed is not None:
            workspace_committed.connect(evidence_refresh.request)
        evidence_refresh.request()

        from screen_selector.selector.application.canvas.presentations.comparison_service import (CanvasComparisonService)
        main_window.canvas_comparison_service = CanvasComparisonService(
            workspace=main_window.canvas_workspace,
            presentation_controller=main_window.canvas_presentation_controller,
            active_binding=main_window.canvas_active_view_binding,
            evidence_widget=evidence,
        )
        main_window.open_canvas_comparison = (
            main_window.canvas_comparison_service.open_canvas_comparison
        )
        main_window.try_open_canvas_comparison = (
            main_window.canvas_comparison_service.try_open_canvas_comparison
        )

        if hasattr(main_window.canvas_controller, "source_image_changed"):
            main_window.canvas_controller.source_image_changed.connect(
                main_window.image_analysis_controller.set_source
            )
        if hasattr(main_window.canvas_controller, "selection_subject_changed"):
            main_window.canvas_controller.selection_subject_changed.connect(
                main_window.image_analysis_controller.handle_selection_subject_changed
            )
        main_window.image_analysis_controller.set_source(
            main_window.canvas_controller.image_source
        )
    except Exception as exc:
        _record_canvas_capability_failure(main_window, "image_analysis", exc)
        logger.exception("Failed to initialize ImageAnalysisWidget")


def bind_canvas_object_state_projection(main_window) -> None:
    """Bind normal edits and history restoration to the same inspector refresh."""
    canvas = main_window.canvas_controller
    refresh = main_window.info_panel_controller.on_canvas_object_state_changed
    canvas.element_visibility_changed.connect(refresh)
    canvas.canvas_object_state_changed.connect(refresh)


def setup_info_panel_and_selection(main_window) -> None:
    """Creates the information panel and configures selection coordination."""
    main_window.info_panel_controller = InfoPanelController(
        main_window=main_window,
        selection_manager=main_window.selection_manager,
        parent=main_window,
    )
    # Each graph crop is bound to its own material and geometry. Timeline
    # navigation changes the Canvas preview, not those verified source inputs.
    # Keep ready crops across frame changes; a new document clears the cache.
    main_window.canvas_controller.project_data_loaded.connect(
        main_window.info_panel_controller._invalidate_graph_thumbnails
    )
    main_window.canvas_controller.area_membership_requested.connect(
        main_window.info_panel_controller._on_canvas_membership_requested
    )
    main_window.canvas_controller.tree_expansion_requested.connect(
        main_window.info_panel_controller.expand_tree_item
    )

    main_window.info_panel_widget = main_window.info_panel_controller.get_view_widget()
    from application_test_lab.context_help import DemoHelpButton
    main_window.inspection_help_button = DemoHelpButton(
        "inspection", main_window.settings_manager, main_window.info_panel_widget)
    main_window.info_panel_widget.tabs.setCornerWidget(
        main_window.inspection_help_button, Qt.Corner.TopRightCorner)

    try:
        from screen_selector.selector.ui.image_inspection.panel import ImageInspectionPanel
        from screen_selector.selector.application.image_inspection_controller import (
            ImageInspectionController,
        )
        from screen_selector.selector.application.magnifier_overlay_provider import (
            CanvasMagnifierOverlayProvider,
        )
        from screen_selector.selector.application.navigator_controller import (
            NavigatorController,
        )
        from screen_selector.selector.ui.image_inspection.navigator_overlay import (
            CanvasNavigatorOverlay,
        )
        main_window.image_inspection_panel = ImageInspectionPanel(main_window)
        view_state_callback = main_window.image_inspection_panel.set_view_state
        main_window.canvas_active_view_binding.register_dependent(
            "image_inspection.view_state",
            lambda context, callback=view_state_callback: (
                main_window.canvas_active_view_binding.bind_view_state(
                    context.view,
                    callback,
                )
            ),
        )
        main_window.image_inspection_panel.grid_toggled.connect(
            main_window.set_pixel_grid_enabled
        )
        main_window._magnifier_overlay_provider = CanvasMagnifierOverlayProvider(
            canvas_view=main_window.canvas_view,
        )
        main_window.canvas_active_view_binding.register_dependent(
            "image_inspection.magnifier",
            lambda context, provider=main_window._magnifier_overlay_provider: (
                provider.bind_canvas_view(context.view)
            ),
        )
        main_window.image_inspection_panel.magnifier_view.set_overlay_provider(
            main_window._magnifier_overlay_provider.snapshot
        )
        main_window._navigator_overlay = CanvasNavigatorOverlay(
            main_window.active_scroll_area.viewport()
        )
        main_window.navigator_controller = NavigatorController(
            canvas_view=main_window.active_canvas_view,
            scroll_area=main_window.active_scroll_area,
            overlay=main_window._navigator_overlay,
            pixel_source_resolver=main_window.canvas_pixel_source_resolver,
            parent=main_window,
        )
        main_window.canvas_active_view_binding.register_dependent(
            "image_inspection.navigator",
            lambda context, controller=main_window.navigator_controller: (
                controller.bind_view(context.view, context.scroll_area)
            ),
        )
        main_window.image_inspection_panel.navigator_toggled.connect(
            main_window.navigator_controller.set_enabled
        )
        main_window.canvas_workspace.navigator_toggled.connect(
            main_window.navigator_controller.set_enabled
        )
        main_window.navigator_controller.enabled_changed.connect(
            main_window.image_inspection_panel.set_navigator_enabled
        )
        main_window.navigator_controller.enabled_changed.connect(
            main_window.canvas_workspace.set_navigator_enabled
        )
        main_window.info_panel_widget.add_image_inspection_tab(main_window.image_inspection_panel)
        magnifier_mode, magnifier_grid, magnifier_crosshair, magnifier_frames = (
            main_window.tools_panel.magnifier_settings()
        )
        _apply_magnifier_settings_to_panel(
            main_window,
            magnifier_mode,
            magnifier_grid,
            magnifier_crosshair,
            magnifier_frames,
        )
        main_window.image_inspection_panel.magnifier_view.set_zoom_settings(
            _magnifier_zoom_settings(main_window)
        )
        if hasattr(main_window.canvas_controller, "canvas_layer_controller"):
            main_window.image_inspection_panel.layer_state_changed.connect(
                main_window.canvas_controller.canvas_layer_controller.set_layer_state
            )
            main_window.image_inspection_panel.layers_widget.layer_order_changed.connect(
                main_window.canvas_controller.canvas_layer_controller.set_layer_order
            )
            main_window.canvas_controller.canvas_layer_controller.state_changed.connect(
                main_window.image_inspection_panel.layers_widget.set_layer_state
            )
            main_window.canvas_controller.canvas_layer_controller.stack_changed.connect(
                main_window.image_inspection_panel.layers_widget.set_layer_stack
            )

        if hasattr(main_window.canvas_controller, "source_image_changed"):
            main_window.canvas_controller.source_image_changed.connect(
                main_window.image_inspection_panel.set_source
            )
            main_window.canvas_controller.source_image_changed.connect(
                main_window.navigator_controller.set_source
            )
            main_window.canvas_controller.source_image_changed.connect(
                lambda _source: _restore_magnifier_visibility_from_settings(
                    main_window
                )
            )
        # Initialize the source immediately if the image is already loaded
        current_source = getattr(main_window.canvas_controller, "image_source", None)
        if current_source is not None:
            main_window.image_inspection_panel.set_source(current_source)
            main_window.navigator_controller.set_source(current_source)
        _restore_magnifier_visibility_from_settings(main_window)

        # Connect the live pixel probe: mouse movement over Canvas updates the magnifier
        try:
            main_window._image_inspection_controller = ImageInspectionController(
                canvas_view=main_window.canvas_view,
                canvas_controller=main_window.canvas_controller,
                pixel_source_resolver=main_window.canvas_pixel_source_resolver,
                parent=main_window,
            )
            main_window.canvas_active_view_binding.register_dependent(
                "image_inspection.probe",
                lambda context, controller=main_window._image_inspection_controller: (
                    controller.bind_canvas_view(context.view, context.pane_id)
                ),
            )
            main_window._image_inspection_controller.live_probe_changed.connect(
                main_window.image_inspection_panel.set_live_probe
            )
            main_window._image_inspection_controller.probe_changed.connect(
                main_window.image_inspection_panel.set_probe
            )
            main_window._image_inspection_controller.inspection_source_changed.connect(
                main_window.image_inspection_panel.set_source
            )
            # Notify the controller that the image source changed
            if hasattr(main_window.canvas_controller, "source_image_changed"):
                main_window.canvas_controller.source_image_changed.connect(
                    main_window._image_inspection_controller.handle_source_changed
                )
            main_window._image_inspection_controller.refresh_inspection_source()
        except Exception as exc:
            _record_canvas_capability_failure(
                main_window,
                "image_inspection.probe",
                exc,
            )
            logger.exception("Failed to wire ImageInspectionController for magnifier probe")
    except Exception as exc:
        _record_canvas_capability_failure(main_window, "image_inspection", exc)
        logger.exception("Failed to initialize ImageInspectionPanel")

    main_window.info_panel_controller.element_selected_in_panel.connect(
        main_window.canvas_controller.update_view_for_selection
    )
    main_window.info_panel_controller.feature_selected_in_panel.connect(
        main_window.canvas_controller.select_feature_on_canvas
    )

    main_window.selection_coordinator = SelectionCoordinator(main_window)
    index_service = FrameBoundImageSeriesIndexService()
    main_window.frame_bound_image_series_index_service = index_service
    main_window.frame_bound_series_capture_controller = (
        FrameBoundSeriesCaptureController(
            main_window,
            index_service=index_service,
            parent=main_window,
        )
    )
    from screen_selector.selector.application.undo.canvas_project_participants import (
        canvas_project_participant_registry,
    )
    from screen_selector.selector.application.undo.canvas_project_state import (
        FRAME_BOUND_INDEX_PARTICIPANT_ID,
    )

    project_participants = canvas_project_participant_registry(
        main_window.canvas_controller
    )
    if project_participants is None:
        raise RuntimeError("Canvas project participant registry is not installed.")
    project_participants.register(
        FRAME_BOUND_INDEX_PARTICIPANT_ID,
        capture=(
            main_window.frame_bound_series_capture_controller.capture_project_state
        ),
        restore=(
            main_window.frame_bound_series_capture_controller.restore_project_state
        ),
        owner=main_window.frame_bound_series_capture_controller,
    )
    main_window.frame_bound_series_capture_controller.status_message.connect(
        lambda message: main_window.statusBar().showMessage(message, 5000)
    )
    main_window.frame_bound_series_capture_controller.capture_added.connect(
        lambda _area_id, _frame_index, _capture: (
            main_window.screen_capture_widget.refresh_frame_bound_series_markers()
        )
    )
    main_window.frame_bound_series_capture_controller.state_changed.connect(
        lambda: main_window.screen_capture_widget.refresh_frame_bound_series_markers()
    )

    if hasattr(main_window.canvas_controller, "selection_subject_changed"):
        main_window.canvas_controller.selection_subject_changed.connect(
            main_window.selection_coordinator.on_subject_selected
        )
    elif hasattr(main_window.canvas_controller, "element_selected_on_canvas"):
        main_window.canvas_controller.element_selected_on_canvas.connect(
            main_window.selection_coordinator.on_element_selected
        )
    else:
        logger.warning("CanvasController has no element_selected_on_canvas signal")
    if hasattr(main_window.canvas_controller, "element_geometry_edit_pending"):
        main_window.canvas_controller.element_geometry_edit_pending.connect(
            main_window.selection_coordinator.on_geometry_edit_pending
        )
    if hasattr(main_window.canvas_controller, "element_geometry_committed"):
        main_window.canvas_controller.element_geometry_committed.connect(
            main_window.selection_coordinator.on_element_geometry_committed
        )
    cv_panel = getattr(main_window, "cv_panel_widget", None)
    source_handler = getattr(cv_panel, "on_source_context_changed", None)
    if callable(source_handler) and hasattr(
        main_window.canvas_controller, "source_image_changed"
    ):
        binder = getattr(cv_panel, "bind_external_signal", None)
        if callable(binder):
            binder(main_window.canvas_controller.source_image_changed, source_handler)
        else:
            main_window.canvas_controller.source_image_changed.connect(source_handler)
    timeline_handler = getattr(cv_panel, "on_timeline_context_changed", None)
    capture_widget = getattr(main_window, "screen_capture_widget", None)
    capture_model = getattr(capture_widget, "model", None) if capture_widget else None
    if callable(timeline_handler) and hasattr(
        capture_model, "timeline_revision_changed"
    ):
        binder = getattr(cv_panel, "bind_external_signal", None)
        if callable(binder):
            binder(capture_model.timeline_revision_changed, timeline_handler)
        else:
            capture_model.timeline_revision_changed.connect(timeline_handler)
    if hasattr(main_window.canvas_controller, "element_selected_on_canvas"):
        main_window.canvas_controller.element_selected_on_canvas.connect(
            main_window.capture_bridge.on_frame_bound_area_selected
        )

    if not hasattr(main_window.canvas_controller, "feature_selected_on_canvas"):
        logger.warning("CanvasController has no feature_selected_on_canvas signal")

    selection_set_signal = getattr(
        main_window.canvas_controller,
        "selection_set_changed",
        None,
    )
    if selection_set_signal is not None:
        selection_set_signal.connect(
            main_window.info_panel_controller.on_canvas_selection_set_changed
        )
    else:
        logger.warning("CanvasController has no SelectionSet signal")
    bind_canvas_object_state_projection(main_window)

    element_controller = getattr(
        main_window.canvas_controller, "element_controller", None
    )
    if hasattr(element_controller, "element_created"):
        element_controller.element_created.connect(
            main_window.selection_coordinator.on_element_created_on_canvas
        )
        from screen_selector.selector.application.selection_ide_handoff_service import (
            SelectionIdeHandoffService,
        )

        main_window.selection_ide_handoff_service = SelectionIdeHandoffService(
            main_window
        )
        element_controller.element_created.connect(
            main_window.selection_ide_handoff_service.handle_element_created
        )
        annotation_updated = getattr(
            getattr(main_window, "voice_annotation_handler", None),
            "annotation_updated",
            None,
        )
        if annotation_updated is not None and hasattr(
            annotation_updated,
            "connect",
        ):
            annotation_updated.connect(
                main_window.selection_ide_handoff_service.handle_voice_annotation_updated
            )
        annotation_cancelled = getattr(
            getattr(main_window, "voice_annotation_handler", None),
            "annotation_cancelled",
            None,
        )
        if annotation_cancelled is not None and hasattr(
            annotation_cancelled,
            "connect",
        ):
            annotation_cancelled.connect(
                main_window.selection_ide_handoff_service.handle_voice_annotation_cancelled
            )
    if hasattr(element_controller, "element_removed"):
        element_controller.element_removed.connect(
            main_window.selection_coordinator.on_element_removed_from_canvas
        )
    feature_controller = getattr(
        main_window.canvas_controller, "feature_controller", None
    )
    if hasattr(feature_controller, "feature_removed"):
        feature_controller.feature_removed.connect(
            lambda _feature_id: main_window.info_panel_controller.refresh_element_tree()
        )

    main_window.canvas_controller.mode_changed.connect(
        main_window.selection_coordinator.update_after_mode_change
    )

    from selection_semantics.qt_bridge import SemanticSelectionCommandBridge
    from selection_semantics.screen_selector_router import (
        ScreenSelectorSemanticCommandRouter,
    )

    main_window.semantic_command_bridge = SemanticSelectionCommandBridge(
        settings_manager=main_window.settings_manager,
        parent=main_window,
    )
    main_window.semantic_command_router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=main_window.semantic_command_bridge,
        parent=main_window,
    )
    _bind_semantic_review_controls(main_window)


def _bind_semantic_review_controls(main_window) -> None:
    tools_panel = getattr(main_window, "tools_panel", None)
    router = getattr(main_window, "semantic_command_router", None)
    if tools_panel is None or router is None:
        logger.error(
            "selection_semantics.review_controls_unavailable: tools panel or router is missing"
        )
        return
    setter = getattr(tools_panel, "set_semantic_review_pending", None)
    if not callable(setter):
        logger.error(
            "selection_semantics.review_controls_unavailable: ToolsPanel has no review state setter"
        )
        return

    def sync_review_controls(_payload=None) -> None:
        previews = router.pending_review_previews()
        setter(bool(previews), previews[-1] if previews else None)

    router.intent_review_queued.connect(sync_review_controls)
    router.intent_review_resolved.connect(sync_review_controls)
    sync_review_controls()


def setup_image_editing(main_window) -> None:
    """Draft edits of the Canvas source; Capture receives the result."""
    from screen_selector.selector.application.image_edit_controller import (
        ImageEditController,
    )
    from screen_selector.selector.ui.dialogs.image_edit_markup_dialog import (
        request_markup_transfer_decision,
    )

    main_window.image_edit_controller = ImageEditController(
        canvas_controller=main_window.canvas_controller,
        capture_widget=getattr(main_window, "screen_capture_widget", None),
        notify=main_window.update_status_bar,
        decision_requester=lambda plan, done: request_markup_transfer_decision(
            main_window, plan, done
        ),
        parent=main_window,
    )
    main_window.tools_panel.bind_image_edit_controller(
        main_window.image_edit_controller,
        main_window.canvas_controller,
    )


def setup_screen_snip(main_window) -> None:
    """Screen snips: a still of the desktop, a pick on it, a frame on the timeline."""
    from screen_selector.selector.application.screen_snip_controller import (
        ScreenSnipController,
    )

    main_window.screen_snip_controller = ScreenSnipController(main_window)
    view = getattr(getattr(getattr(main_window, "screen_capture_widget", None), "controller", None), "view", None)
    signal = getattr(view, "timeline_frame_image_attach_requested", None)
    if signal is not None:
        signal.connect(main_window.screen_snip_controller.attach_image_file_from_user)
    signal = getattr(view, "timeline_frame_layout_edit_requested", None)
    if signal is not None:
        signal.connect(main_window.screen_snip_controller.edit_frame_layout_from_user)
    from screen_selector.selector.ui.canvas.frame_pieces import FramePiecesCanvasController

    main_window.frame_pieces_controller = FramePiecesCanvasController(
        main_window, main_window.screen_snip_controller)


def finalize_main_window_ui(main_window) -> None:
    """Assembles the shell part of the window and the final connections."""
    dock_surfaces = DockBuilder().build(main_window)
    try:
        from ui_common.agent_ui_hooks import agent_ui_hooks

        agent_ui_hooks().install_selector_chat_tab(main_window)
    except Exception:
        logger.exception("agent.selector_chat_tab_install_failed")
    try:
        agent_ui_hooks().install_selector_agent_places(main_window)
    except Exception:
        logger.exception("agent.selector_places_install_failed")
    setup_image_editing(main_window)
    setup_screen_snip(main_window)
    main_window._register_main_cv_history()
    register_action_cv_history = getattr(
        main_window,
        "_register_action_cv_history",
        None,
    )
    if callable(register_action_cv_history):
        register_action_cv_history()
    sync_capture_project_context = getattr(
        main_window,
        "_sync_capture_project_context",
        None,
    )
    if callable(sync_capture_project_context):
        sync_capture_project_context()

    def refresh_feature_assets_review() -> None:
        widget = getattr(main_window, "feature_assets_review_widget", None)
        canvas = getattr(main_window, "canvas_controller", None)
        if widget is None or canvas is None:
            return
        widget.set_features(
            getattr(canvas, "features_map", {}),
            project_file_path=getattr(canvas, "current_project_file_path", None),
            data_manager=getattr(canvas, "data_manager", None),
        )

    def open_feature_asset(path: str) -> None:
        asset_path = Path(str(path or ""))
        if not asset_path.exists():
            main_window.statusBar().showMessage(
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Файл артефакта не найден.",
                ),
                5000,
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(asset_path)))

    def resave_feature_assets(feature_id: str) -> None:
        canvas = getattr(main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None) if canvas else None
        features = getattr(canvas, "features_map", {}) if canvas else {}
        feature = (
            features.get(str(feature_id or "")) if isinstance(features, dict) else None
        )
        project_file_path = (
            getattr(canvas, "current_project_file_path", None) if canvas else None
        )
        if feature is None or data_manager is None:
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Признак для пересохранения не найден.",
                ),
            )
            return None
        if not project_file_path:
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Сначала сохраните проект, чтобы создать хранилище артефактов.",
                ),
            )
            return None
        refresh_result = None
        refreshed = False
        if hasattr(data_manager, "refresh_feature_assets"):
            refresh_result = data_manager.refresh_feature_assets(
                feature,
                str(project_file_path),
            )
            refreshed = bool(refresh_result)
        if not refreshed:
            error = str(getattr(refresh_result, "error", "") or "").strip()
            message = (
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Не удалось пересохранить артефакты признака: {error}",
                ).format(error=error)
                if error
                else QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Не удалось пересохранить артефакты признака.",
                )
            )
            _show_feature_asset_repair_error(
                main_window,
                message,
            )
            return refresh_result
        with _suppress_project_dirty_bridge(main_window):
            if hasattr(canvas, "features_changed_signal"):
                canvas.features_changed_signal.emit()
            else:
                refresh_feature_assets_review()
                main_window.mark_dirty_from_canvas()
        if hasattr(canvas, "update_view"):
            canvas.update_view()
        main_window.statusBar().showMessage(
            QCoreApplication.translate(
                "SelectorMainWindowSetup",
                "Артефакты признака пересохранены.",
            ),
            5000,
        )
        return refresh_result

    def refresh_source_image_snapshots() -> None:
        canvas = getattr(main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None) if canvas else None
        project_file_path = (
            getattr(canvas, "current_project_file_path", None) if canvas else None
        )
        if data_manager is None:
            _show_source_image_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Сервис восстановления исходных изображений недоступен.",
                ),
            )
            return None
        if not project_file_path:
            _show_source_image_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Сначала сохраните проект, чтобы создать хранилище артефактов.",
                ),
            )
            return None
        refresh_snapshots = getattr(
            data_manager,
            "refresh_source_image_snapshots",
            None,
        )
        if not callable(refresh_snapshots):
            _show_source_image_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Сервис восстановления исходных изображений недоступен.",
                ),
            )
            return None
        result = refresh_snapshots(str(project_file_path))
        if not bool(result):
            error = str(getattr(result, "error", "") or "").strip()
            message = (
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Не удалось восстановить исходные изображения проекта: {error}",
                ).format(error=error)
                if error
                else QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Не удалось восстановить исходные изображения проекта.",
                )
            )
            _show_source_image_repair_error(main_window, message)
            return result
        with _suppress_project_dirty_bridge(main_window):
            refresh_feature_assets_review()
            if hasattr(canvas, "update_view"):
                canvas.update_view()
            if hasattr(main_window, "mark_dirty_from_canvas"):
                main_window.mark_dirty_from_canvas()
        source_images = list(getattr(result, "source_images", ()) or ())
        main_window.statusBar().showMessage(
            QCoreApplication.translate(
                "SelectorMainWindowSetup",
                "Восстановлено исходных изображений проекта: {count}.",
            ).format(count=len(source_images)),
            5000,
        )
        return result

    def resave_problem_feature_assets(feature_ids: object) -> None:
        canvas = getattr(main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None) if canvas else None
        features = getattr(canvas, "features_map", {}) if canvas else {}
        project_file_path = (
            getattr(canvas, "current_project_file_path", None) if canvas else None
        )
        if isinstance(feature_ids, str):
            raw_feature_ids = [feature_ids]
        else:
            try:
                raw_feature_ids = list(feature_ids or [])
            except TypeError:
                raw_feature_ids = [feature_ids]
        requested_ids = [
            str(feature_id or "").strip()
            for feature_id in raw_feature_ids
            if str(feature_id or "").strip()
        ]
        if not requested_ids:
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Нет проблемных артефактов признаков для пересохранения.",
                ),
            )
            return
        if data_manager is None or not isinstance(features, dict):
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Сервис пересохранения артефактов признаков недоступен.",
                ),
            )
            return
        if not project_file_path:
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Сначала сохраните проект, чтобы создать хранилище артефактов.",
                ),
            )
            return
        feature_objects = [
            features[feature_id]
            for feature_id in requested_ids
            if feature_id in features
        ]
        if not feature_objects:
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Проблемные признаки для пересохранения не найдены.",
                ),
            )
            return
        batch_refresh = getattr(data_manager, "refresh_feature_assets_batch", None)
        if not callable(batch_refresh):
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Batch repair артефактов признаков не поддерживается.",
                ),
            )
            return
        result = batch_refresh(
            feature_objects,
            str(project_file_path),
        )
        total = int(result.get("total", 0) or 0)
        ok_count = int(result.get("ok_count", 0) or 0)
        failed_count = int(result.get("failed_count", 0) or 0)
        if failed_count:
            first_error = str(result.get("first_error") or "").strip()
            _show_feature_asset_repair_error(
                main_window,
                QCoreApplication.translate(
                    "SelectorMainWindowSetup",
                    "Часть артефактов признаков не пересохранена: {failed}/{total}. Первая ошибка: {error}",
                ).format(
                    failed=failed_count,
                    total=total,
                    error=first_error or "unknown",
                ),
            )
            if not ok_count:
                return
        if ok_count:
            with _suppress_project_dirty_bridge(main_window):
                if hasattr(canvas, "features_changed_signal"):
                    canvas.features_changed_signal.emit()
                else:
                    refresh_feature_assets_review()
                    main_window.mark_dirty_from_canvas()
            if hasattr(canvas, "update_view"):
                canvas.update_view()
        main_window.statusBar().showMessage(
            QCoreApplication.translate(
                "SelectorMainWindowSetup",
                "Пересохранено артефактов признаков: {ok}/{total}.",
            ).format(ok=ok_count, total=total),
            5000,
        )

    main_window.refresh_feature_assets_review = refresh_feature_assets_review
    main_window.open_feature_asset = open_feature_asset
    main_window.resave_feature_assets = resave_feature_assets
    main_window.refresh_source_image_snapshots = refresh_source_image_snapshots
    main_window.resave_problem_feature_assets = resave_problem_feature_assets
    main_window._capture_ui_connected = False
    main_window.tools_dock.setVisible(True)
    main_window.info_dock.setVisible(True)
    connect_capture_ui(main_window)

    MenuBuilder().build(main_window)

    if hasattr(main_window.canvas_controller, "project_data_loaded"):
        main_window.canvas_controller.project_data_loaded.connect(
            main_window.on_project_loaded
        )
    else:
        logger.warning(
            "CanvasController has no project_data_loaded signal. "
            "Updates after loading may be incomplete."
        )

    for content_signal in (
        main_window.canvas_controller.source_image_changed,
        main_window.canvas_controller.elements_changed_signal,
        main_window.canvas_controller.features_changed_signal,
    ):
        content_signal.connect(main_window.project_state.content_changed)

    if hasattr(main_window.canvas_controller, "elements_changed_signal"):
        main_window.canvas_controller.elements_changed_signal.connect(
            main_window.info_panel_controller.refresh_dataset_areas
        )
        main_window.canvas_controller.elements_changed_signal.connect(
            main_window.mark_dirty_from_canvas
        )
    else:
        logger.warning(
            "CanvasController has no elements_changed_signal. "
            "Unsaved change tracking may not work."
        )
    if hasattr(main_window.canvas_controller, "features_changed_signal"):
        main_window.canvas_controller.features_changed_signal.connect(
            main_window.info_panel_controller.refresh_element_tree
        )
        main_window.canvas_controller.features_changed_signal.connect(
            refresh_feature_assets_review
        )
        main_window.canvas_controller.features_changed_signal.connect(
            main_window.mark_dirty_from_canvas
        )
    else:
        logger.warning(
            "CanvasController has no features_changed_signal. "
            "Feature tracking may not work."
        )
    if hasattr(main_window.canvas_controller, "edges_changed_signal"):
        main_window.canvas_controller.edges_changed_signal.connect(
            main_window.info_panel_controller.refresh_element_tree
        )
        main_window.canvas_controller.edges_changed_signal.connect(
            main_window.mark_dirty_from_canvas
        )
    else:
        logger.warning(
            "CanvasController has no edges_changed_signal. "
            "Relation tracking may not update the info panel."
        )

    main_window.setCentralWidget(main_window.canvas_workspace)
    from learning_workspace import LearningWorkspaceCoordinator

    runtime_dependencies_opener = (
        main_window.open_runtime_dependencies_settings
        if callable(
            getattr(
                main_window,
                "on_runtime_dependencies_requested_callback",
                None,
            )
        )
        else None
    )
    main_window.learning_workspace = LearningWorkspaceCoordinator(
        main_window,
        workspace_root=getattr(main_window, "learning_workspace_root", None),
        runtime_dependencies_opener=runtime_dependencies_opener,
    )
    from .timeline_presentations import SelectorTimelinePresentations

    main_window.timeline_presentations = SelectorTimelinePresentations(main_window)
    from .frame_markup_highlight import SelectorFrameMarkupHighlight

    main_window.frame_markup_highlight = SelectorFrameMarkupHighlight(main_window)
    from screen_selector.selector.ui.canvas.workspace.markup_crop_button import CanvasMarkupCropButton
    from .markup_crop_view import SelectorMarkupCropView

    main_window.markup_crop_view = SelectorMarkupCropView(main_window)
    from .timeline_markup_snapshot import SelectorTimelineMarkupSnapshot

    main_window.timeline_markup_snapshot = SelectorTimelineMarkupSnapshot(main_window)
    from screen_selector.selector.ui.canvas.project_map.controller import CanvasProjectMap
    from screen_selector.selector.ui.canvas.project_map.layer import CanvasMapLayer

    main_window.canvas_controller.project_map = CanvasProjectMap(
        main_window.canvas_controller, main_window.screen_capture_widget,
        learning=main_window.learning_workspace,
        temporal_owner=main_window.temporal_markup_project_owner,
        temporal_service=main_window.temporal_markup_service_provider,
        history=getattr(main_window, "project_undo_service", None),
    )
    main_window.canvas_map_layer = CanvasMapLayer(main_window)
    from screen_selector.selector.ui.canvas.companion import CanvasCompanion

    places_view = getattr(main_window, "agent_place_view", None)
    monitor = None
    if places_view is not None:
        from screen_selector.selector.ui.canvas.agent_monitor import AgentMonitor

        monitor = AgentMonitor(main_window, places_view)
    main_window.canvas_companion = CanvasCompanion(
        main_window, agent_view=places_view, monitor=monitor, processing=main_window.canvas_cv_settings,
        agent=main_window.agent_places.companion_agent(places_view) if places_view is not None else None)
    if places_view is not None:
        from screen_selector.selector.ui.canvas.agent_proposals import AgentProposals

        main_window.agent_proposals = AgentProposals(main_window, places_view)
        main_window.agent_places.reset.connect(main_window.canvas_companion.reset_agent)
        if (chat_tab := getattr(main_window, "agent_chat_tab", None)) is not None:
            chat_tab.follow_agent(main_window.canvas_companion.agent)
    from .canvas_image_history import SelectorCanvasImageHistory

    # Every Canvas pane remembers the images it showed (arrows above the pane).
    from ai_agent.activity import is_agent_acting

    main_window.canvas_image_history = SelectorCanvasImageHistory(main_window, agent_acting=is_agent_acting)
    controls = main_window.canvas_workspace.controls_widget
    main_window.canvas_markup_crop_button = CanvasMarkupCropButton(main_window.markup_crop_view, controls)
    controls.layout().insertWidget(
        controls.layout().indexOf(main_window.canvas_workspace.fit_all_button) + 1,
        main_window.canvas_markup_crop_button,
    )
    from screen_selector.selector.application.code_navigation import (
        install_code_navigation,
    )

    install_code_navigation(main_window)
    if hasattr(main_window.canvas_controller, "project_data_loaded"):
        main_window.canvas_controller.project_data_loaded.connect(
            main_window._sync_learning_after_project_load
        )
    from screen_selector.selector.ui.canvas.workspace.authoring_status_bar import CanvasAuthoringStatusBar
    from PySide6.QtCore import Qt

    main_window.canvas_authoring_status = CanvasAuthoringStatusBar(main_window)
    from screen_selector.selector.ui.shell.panel_toggles import PanelToggles

    # The status row ends with the panel switches: one click gives the Canvas
    # the room of a dock and brings the dock back.
    main_window.panel_toggles = PanelToggles(main_window, main_window.canvas_authoring_status)
    main_window.canvas_authoring_status.addWidget(main_window.panel_toggles)
    # The status shares the menu-bar row with the mode controls (wraps only
    # when the controls do not fit); see header_strip.
    from screen_selector.selector.ui.shell.header_strip import install_header_strip

    install_header_strip(main_window)
    main_window.statusBar().showMessage(QCoreApplication.translate('SelectorMainWindowSetup', "Готово"))
    panel = main_window.tools_panel
    # The saved click-to-create option reaches the Canvas owner once it exists.
    if panel.click_create and not main_window.canvas_controller.set_click_create(True):
        panel.set_click_create(False, persist=False)
    from screen_selector.selector.ui.tools.panel_components.catalog import (
        DEFAULT_TOOL_MODE,
    )

    main_window.set_mode(DEFAULT_TOOL_MODE)
    main_window.window_mode_manager = WindowModeManager()
    load_window_state(main_window)
    from screen_selector.selector.plugin_host import install_selector_plugins
    install_selector_plugins(main_window, surfaces=dock_surfaces)


def connect_capture_ui(main_window) -> None:
    if getattr(main_window, "_capture_ui_connected", False):
        return
    if getattr(main_window, "screen_capture_widget", None) is None:
        logger.error("Cannot connect capture UI: screen_capture_widget is missing")
        return

    # Capture is created by DockBuilder in finalize_main_window_ui, after the
    # InfoPanel and selection owners. Compose their bridge only at this seam.
    from screen_selector.selector.application.clip_group_bridge import ClipGroupBridge

    main_window.clip_group_bridge = ClipGroupBridge(main_window)

    refresh_feature_assets_review = getattr(
        main_window,
        "refresh_feature_assets_review",
        None,
    )
    open_feature_asset = getattr(main_window, "open_feature_asset", None)
    resave_feature_assets = getattr(main_window, "resave_feature_assets", None)
    resave_problem_feature_assets = getattr(
        main_window,
        "resave_problem_feature_assets",
        None,
    )
    refresh_source_image_snapshots = getattr(
        main_window,
        "refresh_source_image_snapshots",
        None,
    )

    if hasattr(main_window, "feature_assets_review_widget"):
        main_window.feature_assets_review_widget.refresh_requested.connect(
            refresh_feature_assets_review
        )
        main_window.feature_assets_review_widget.open_asset_requested.connect(
            open_feature_asset
        )
        main_window.feature_assets_review_widget.resave_feature_assets_requested.connect(
            resave_feature_assets
        )
        main_window.feature_assets_review_widget.resave_problem_feature_assets_requested.connect(
            resave_problem_feature_assets
        )
        main_window.feature_assets_review_widget.refresh_source_images_requested.connect(
            refresh_source_image_snapshots
        )
        main_window.feature_assets_review_widget.feature_selected.connect(
            main_window.canvas_controller.select_feature_on_canvas
        )
        main_window.feature_assets_review_widget.feature_selected.connect(
            main_window.info_panel_controller.update_for_new_feature_selection
        )
        if callable(refresh_feature_assets_review):
            refresh_feature_assets_review()

    capture_widget = main_window.screen_capture_widget
    for recording_signal in (
        capture_widget.recording_started,
        capture_widget.recording_paused,
        capture_widget.recording_resumed,
        capture_widget.recording_stopped,
    ):
        recording_signal.connect(main_window.project_state.refresh_soon)
    capture_widget.media_import_state_changed.connect(
        main_window.project_state.import_state_changed
    )
    capture_widget.controller.model.timeline_revision_changed.connect(
        main_window.project_state.frames_changed
    )
    main_window.screen_capture_widget.frame_captured.connect(
        main_window.capture_bridge.on_screen_frame_captured
    )
    main_window.screen_capture_widget.set_frame_bound_series_source(
        main_window.frame_bound_series_capture_controller
    )
    main_window.screen_capture_widget.frame_selected.connect(
        main_window.capture_bridge.on_screen_frame_selected
    )
    main_window.screen_capture_widget.timeline_selection_changed.connect(
        main_window.capture_bridge.on_timeline_selection_changed
    )
    main_window.capture_bridge.on_timeline_selection_changed()
    capture_model = getattr(
        getattr(main_window.screen_capture_widget, "controller", None),
        "model",
        None,
    )
    current_frame_changed = getattr(capture_model, "current_frame_changed", None)
    if hasattr(current_frame_changed, "connect"):
        current_frame_changed.connect(
            main_window.capture_bridge.on_frame_bound_current_frame_changed
        )
    else:
        logger.error(
            "Frame-bound series capture cannot subscribe to current_frame_changed."
        )
    main_window.screen_capture_widget.timeline_track_item_clicked.connect(
        main_window.capture_bridge.on_timeline_track_item_clicked
    )
    if hasattr(main_window, "action_cv_review_widget"):
        main_window.action_cv_review_widget.status_changed.connect(
            main_window.capture_bridge.on_action_cv_review_status_changed
        )
        main_window.action_cv_review_widget.project_import_requested.connect(
            main_window.capture_bridge.on_action_cv_project_import_requested
        )
        main_window.action_cv_review_widget.retry_requested.connect(
            main_window.capture_bridge.on_action_cv_retry_requested
        )
        main_window.action_cv_review_widget.cancel_requested.connect(
            main_window.capture_bridge.on_action_cv_cancel_requested
        )
        main_window.action_cv_review_widget.settings_requested.connect(
            main_window.capture_bridge.on_action_cv_review_settings_requested
        )
        local_history_changed = getattr(
            main_window.action_cv_review_widget,
            "local_history_changed",
            None,
        )
        register_action_cv_history = getattr(
            main_window,
            "_register_action_cv_history",
            None,
        )
        if hasattr(local_history_changed, "connect") and callable(
            register_action_cv_history
        ):
            local_history_changed.connect(register_action_cv_history)

    if hasattr(main_window.settings_manager, "getValue"):
        show_cv_review = main_window.settings_manager.getValue(
            "ui/show_cv_review_dock",
            default_value=False,
        )
        main_window.action_cv_review_dock.setVisible(show_cv_review)
    else:
        main_window.action_cv_review_dock.setVisible(False)

    main_window._capture_ui_connected = True


def ensure_capture_ui(main_window, *, show: bool = False):
    if getattr(main_window, "capture_dock", None) is None:
        logger.error("Capture UI invariant broken: capture_dock is missing")
        raise RuntimeError("Capture UI was not created during selector startup.")
    connect_capture_ui(main_window)

    dock = getattr(main_window, "capture_dock", None)
    if dock is not None and show:
        dock.setVisible(True)
        dock.raise_()
        activator = getattr(dock, "activateWindow", None)
        if callable(activator):
            activator()
    return dock
