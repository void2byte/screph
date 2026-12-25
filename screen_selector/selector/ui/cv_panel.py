from ui_common import notifications

import logging

from PySide6.QtCore import QCoreApplication, QObject, QEvent, Qt, Signal
from PySide6.QtWidgets import QWidget

from screen_selector.cv.results import (
    export_mask_png,
    export_mask_svg,
    export_overlay_png,
    export_svg,
    save_mask_to_results,
    save_panel_results,
)
from screen_selector.cv.presets import load_presets as presets_load
from screen_selector.cv import segmentation as cv_segmentation
from screen_selector.cv.segmentation import (
    handle_existing_result_click,
    handle_existing_result_hover,
)
from screen_selector.cv.panel import actions as cvp_actions
from screen_selector.cv.panel import elements as cvp_elements
from screen_selector.cv.panel import mode as cvp_mode
from screen_selector.cv.panel import overlay as cvp_overlay
from screen_selector.cv.panel import params as cvp_params
from screen_selector.cv.panel import presets as cvp_presets
from screen_selector.cv.panel import segmentation as cvp_segmentation
from screen_selector.cv.panel import tooltips as cvp_tooltips
from screen_selector.cv.panel import translation as cvp_translation
from screen_selector.cv.panel import widget_setup as cvp_widget_setup
from screen_selector.cv.panel.settings_access import (
    save_cv_panel_per_segment_color_for_panel,
)
from screen_selector.cv.task_catalog_rollout import (
    install_task_catalog_surface_if_enabled,
)
from screen_selector.cv.history import (
    mark_context_edit_pending,
    clear_context_edit_pending,
    mark_context_stale,
)
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)
from screen_selector.cv.panel.context_ports import CVPanelContextPorts
from screen_selector.cv.panel.execution_context import CVPanelExecutionContext
from screen_selector.cv.panel.roles import CVPanelRole


logger = logging.getLogger(__name__)


class CVPanel(QWidget):
    result_ready = Signal(object)
    result_persisted = Signal(object)

    def __init__(
        self,
        main_window,
        *,
        execution_context: CVPanelExecutionContext | None = None,
        context_ports: CVPanelContextPorts | None = None,
    ):
        from screen_selector.cv.panel.context_adapters import (
            build_main_panel_execution_context,
            build_main_panel_ports,
        )

        context = execution_context or build_main_panel_execution_context(main_window)
        super().__init__(main_window)
        ports = context_ports
        if ports is None:
            if context.role is not CVPanelRole.MAIN_ROI:
                raise ValueError(
                    "presentation CVPanel requires explicit presentation-scoped ports"
                )
            ports = build_main_panel_ports(main_window, context)
        self.execution_context = context
        self.context_ports = ports
        self._cv_request_revision = context.context_token.request_revision
        self._cv_external_connections: list[tuple[object, object]] = []
        self._cv_owned_dialogs: list[object] = []
        self._cv_shutdown = False
        ports_for_destroy = ports
        self.destroyed.connect(lambda *_args: ports_for_destroy.close())
        if context.role is CVPanelRole.MAIN_ROI:
            cvp_widget_setup.initialize_panel(self, main_window)
            try:
                install_task_catalog_surface_if_enabled(self)
            except Exception:
                logger.exception("cv.task_catalog.install_failed")
        else:
            cvp_widget_setup.initialize_presentation_panel(self, main_window)
        from screen_selector.cv.code_export.panel_ui import CVDeliveryBar
        self.cv_delivery_bar = CVDeliveryBar(self, main_window)
        if self.panel_role is CVPanelRole.MAIN_ROI:
            self.secondary_controls_layout.addWidget(self.cv_delivery_bar)
        else:
            self.layout().insertWidget(0, self.cv_delivery_bar)
        from screen_selector.cv.auto_tune.tasks import AutoTuneTasks

        self.auto_tune_tasks = AutoTuneTasks(self)
        self.context_ports.close_callbacks.append(self.auto_tune_tasks.shutdown)
        if (self.panel_role is CVPanelRole.MAIN_ROI
                and getattr(main_window, "canvas_controller", None) is not None):
            from screen_selector.cv.auto_tune.background import BackgroundAutoTuneController
            self.background_auto_tune = BackgroundAutoTuneController(self)
            self.context_ports.close_callbacks.append(self.background_auto_tune.shutdown)
        if self.panel_role is CVPanelRole.MAIN_ROI:
            from screen_selector.cv.frame_trials.controller import FrameTrialsController
            self.frame_trials = FrameTrialsController(self)
            self.frame_trials.bind_host(getattr(self, "capture_bar", None))
            self.frame_trial_controls.bind(self.frame_trials)

    @property
    def panel_role(self) -> CVPanelRole:
        return self.execution_context.role

    def current_result_receipt(self):
        from screen_selector.cv.panel.result_observation import current_result_receipt
        return current_result_receipt(self)

    def cv_practice_context(self, guide_id=None) -> dict:
        from screen_selector.cv.practice.discovery import describe_practice
        return describe_practice(self, guide_id)

    def open_cv_practice(self, guide_id=None) -> bool:
        context = self.cv_practice_context(guide_id)
        if not context["available"]:
            return False
        from screen_selector.cv.practice.session import PracticeSession
        if not hasattr(self, "cv_practice"):
            self.cv_practice = PracticeSession(self, context["guide_id"])
            self.context_ports.close_callbacks.append(self.cv_practice.close)
        else:
            self.cv_practice.select_lesson(context["guide_id"])
        self.cv_practice.open()
        return True

    def bind_external_signal(self, signal, slot) -> None:
        pair = (signal, slot)
        if pair in self._cv_external_connections:
            return
        signal.connect(slot)
        self._cv_external_connections.append(pair)

    def register_owned_dialog(self, dialog):
        if dialog is not None and dialog not in self._cv_owned_dialogs:
            self._cv_owned_dialogs.append(dialog)
            dialog.destroyed.connect(lambda *_args, owned=dialog: self.unregister_owned_dialog(owned))
        return dialog

    def unregister_owned_dialog(self, dialog) -> None:
        if dialog in self._cv_owned_dialogs:
            self._cv_owned_dialogs.remove(dialog)

    def shutdown(self) -> None:
        host = getattr(self, "workspace_plugin_host", None)
        if host is not None and not host._drained:
            host.shutdown(self.shutdown)
            return
        if self._cv_shutdown:
            return
        self._cv_shutdown = True
        # Detach observers before panel/editor senders start shutting down.
        agent_bridge = getattr(self, "ai_agent_cv_signal_bridge", None)
        if agent_bridge is not None:
            agent_bridge.disconnect()
        self.auto_tune_tasks.shutdown()
        new_region_auto_tune = getattr(self, "new_region_auto_tune", None)
        if new_region_auto_tune is not None:
            new_region_auto_tune.close()
        background_auto_tune = getattr(self, "background_auto_tune", None)
        if background_auto_tune is not None:
            background_auto_tune.shutdown()
        automatic = getattr(self, "automatic_compute", None)
        if automatic is not None:
            automatic.shutdown()
        workspace = getattr(self, "pipeline_editor", None)
        if getattr(workspace, "variant_lab", None) is not None:
            workspace.close()
        point_prompt = getattr(self, "point_prompt_candidate_controller", None)
        if point_prompt is not None:
            point_prompt.shutdown()
        for signal, slot in reversed(self._cv_external_connections):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._cv_external_connections.clear()
        for dialog in tuple(self._cv_owned_dialogs):
            try:
                dialog.close()
            except (RuntimeError, AttributeError):
                pass
        self._cv_owned_dialogs.clear()
        self.context_ports.close()

    def closeEvent(self, event) -> None:
        from application_plugins.workspace_host import close_workspace_plugins
        if not close_workspace_plugins(self, event):
            return
        self.shutdown()
        super().closeEvent(event)

    def _connect_action_signals(self):
        self.apply_btn.clicked.connect(lambda _checked=False: self.apply(force_save=True))
        self.save_btn.clicked.connect(self.save)
        self.save_to_results_btn.clicked.connect(self.save_mask_to_results)
        self.save_segments_btn.clicked.connect(self.save_segments_to_results)
        self.edit_segment_colors_btn.clicked.connect(self.edit_segment_colors)
        self.add_btn.clicked.connect(self.add_elements)
        self.reset_btn.clicked.connect(self.reset_params)
        self.export_svg_btn.clicked.connect(self.export_svg)
        self.export_png_btn.clicked.connect(self.export_png)
        self.export_mask_svg_btn.clicked.connect(self.export_mask_svg)
        self.export_mask_png_btn.clicked.connect(self.export_mask_png)
        self.clear_overlay_btn.clicked.connect(self.clear_overlay)
        self.apply_to_full_image_chk.toggled.connect(
            lambda checked: cv_segmentation.on_apply_to_full_image_toggled(
                self, checked
            )
        )

        def _save_per_segment_color(checked: bool):
            save_cv_panel_per_segment_color_for_panel(self, checked)

        self.per_segment_color_chk.toggled.connect(_save_per_segment_color)

    def _connect_overlay_signals(self):
        def _update_and_save():
            self._update_overlay_if_any()
            cvp_params.save_control_values(self)

        self.alpha_slider.valueChanged.connect(_update_and_save)
        self.color_r.valueChanged.connect(_update_and_save)
        self.color_g.valueChanged.connect(_update_and_save)
        self.color_b.valueChanged.connect(_update_and_save)
        self.stroke_width.valueChanged.connect(_update_and_save)

        def _toggle_and_save(checked: bool):
            self.toggle_overlay(checked)
            cvp_params.save_control_values(self)

        self.show_overlay_chk.toggled.connect(_toggle_and_save)
        self.fill_overlay_chk.toggled.connect(_update_and_save)

        def _pick_and_save():
            self.pick_overlay_color()
            cvp_params.save_control_values(self)

        self.pick_color_btn.clicked.connect(_pick_and_save)
        self.pipette_btn.clicked.connect(self.activate_pipette)

    def _mark_params_dirty(self, *args):
        cvp_params.mark_params_dirty(self, *args)

    def edit_segment_colors(self):
        cvp_overlay.edit_segment_colors(self)

    def _accept_hover_segment(self):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key

        mode_key = get_current_algo_mode_key(self)
        if mode_key != "Seg-YOLO":
            return
        if not self.apply_to_full_image_chk.isChecked():
            return
        idx = self._hover_suggested_idx
        if idx is None:
            return
        try:
            self._segment_extractor.extract_and_update_panel(int(idx))
        except Exception:
            pass

    def _on_mode_changed(self, *args):
        cvp_mode.on_mode_changed(self, *args)

    def _on_delegate_algo_toggled(self, checked: bool):
        from screen_selector.cv.auto_tune import on_delegate_algo_toggled

        on_delegate_algo_toggled(self, checked)

    def _on_auto_tune_mode_changed(self, _index: int):
        from screen_selector.cv.auto_tune import on_auto_tune_mode_changed

        on_auto_tune_mode_changed(self)

    def _update_auto_tune_button_label(self):
        from screen_selector.cv.auto_tune import update_auto_tune_button_label

        update_auto_tune_button_label(self)

    def _on_auto_tune(self):
        from screen_selector.cv.auto_tune import start_auto_tune_async

        self.prepare_context_sensitive_operation("auto_tune")
        start_auto_tune_async(self, show_dialog=True)

    def _start_auto_tune_async(self, selection_guard_id=None):
        from screen_selector.cv.auto_tune import start_auto_tune_async

        start_auto_tune_async(self, selection_guard_id=selection_guard_id)

    def update_llm_debug(
        self,
        request_info: str = None,
        response_info: str = None,
        append: bool = False,
        image_preview=None,
        context_image_preview=None,
    ):
        from screen_selector.cv.auto_tune import update_llm_debug

        update_llm_debug(
            self,
            request_info,
            response_info,
            append,
            image_preview,
            context_image_preview,
        )

    def apply(
        self,
        force_save: bool = True,
        show_warning_dialogs: bool | None = None,
        *,
        series_target_element_id: str = "",
        series_annotation: str = "",
        series_replace_image_path: str = "",
        save_mask_as_new: bool = False,
        automatic: bool = False,
        explicit_run: bool = False,
        initiator: str = "user",
    ):
        from screen_selector.cv.panel.apply_handler import execute_apply
        from screen_selector.cv.variant_lab.editor_scope import dispatch_scoped_apply

        if dispatch_scoped_apply(self):
            return
        if not automatic:
            policy = getattr(self, "automatic_compute", None)
            if policy is not None:
                policy.invalidate()
        self.prepare_context_sensitive_operation("cv_apply")
        execute_apply(
            self,
            force_save=force_save,
            show_warning_dialogs=show_warning_dialogs,
            series_target_element_id=series_target_element_id,
            series_annotation=series_annotation,
            series_replace_image_path=series_replace_image_path,
            save_mask_as_new=save_mask_as_new,
            automatic=automatic,
            explicit_run=explicit_run,
            initiator=initiator,
        )

    def _on_cv_apply_terminal(
        self,
        *,
        force_save: bool,
        live_preview: bool = False,
    ) -> None:
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            if force_save:
                self.context_ports.history.record(self)
            return
        # Live pipeline previews already publish result_ready. Rebuilding every
        # auxiliary workspace synchronously inside the QThread completion
        # signal is redundant and can re-enter Qt painting while the method
        # graph is processing that same result.
        if not live_preview:
            self._refresh_mode_workspaces_for_context("cv_apply")
        has_result = any(
            (
                self.last_mask is not None,
                getattr(self, "last_detections", None) is not None,
                getattr(self, "last_elements", None) is not None,
                getattr(self, "last_text", None) not in (None, ""),
                bool(getattr(self, "last_metrics", None)),
            )
        )
        if force_save and has_result:
            self.context_ports.history.record(self)

    def undo_apply(self):
        self.context_ports.history.undo(self)

    def redo_apply(self):
        self.context_ports.history.redo(self)

    def sync_to_selected_element(
        self,
        element_id: str | None,
        *,
        stale_policy: str | None = None,
        refresh_mode_workspaces: bool = True,
        preserve_cv_draft: bool = False,
    ) -> bool:
        trials = getattr(self, "frame_trials", None)
        if trials is not None and trials.intercept_context_change():
            return False
        restored = self.context_ports.history.sync(
            self,
            element_id,
            stale_policy=stale_policy,
            preserve_cv_draft=preserve_cv_draft,
        )
        if refresh_mode_workspaces:
            self._refresh_mode_workspaces_for_context("selection_changed")
        return restored

    def discard_element_history(self, element_id: str | None) -> int:
        return self.context_ports.history.discard(self, element_id)

    def current_selection_context_token(self) -> SelectionContextToken:
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            token = self.execution_context.context_token
            return SelectionContextToken.from_value(
                {
                    "element_id": token.presentation_id,
                    "source_revision": token.source_revision,
                    "geometry_revision": token.context_revision,
                    "timeline_revision": token.material_revision,
                }
            )
        router = getattr(self, "roi_source_router", None)
        routed_context = getattr(router, "selection_context_token", None)
        if callable(routed_context):
            return SelectionContextToken.from_value(routed_context(self))
        canvas = getattr(self.mw, "canvas_controller", None)
        builder = getattr(canvas, "build_selection_context_token", None)
        subject = getattr(canvas, "selection_subject", None)
        selected = str(getattr(subject, "id", "") or "")
        manager = getattr(self.mw, "selection_manager", None)
        getter = getattr(manager, "get_element_by_id", None)
        element = getter(selected) if selected and callable(getter) else None
        if is_geometry_only_selection_area(element):
            selected = ""
        return SelectionContextToken.from_value(
            builder(selected) if callable(builder) else {"element_id": selected}
        )

    def active_cv_roi_element_id(self) -> str:
        """Return the image-backed element currently owned by the CV ROI context."""

        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            return ""
        history = getattr(self, "_history_manager", None)
        context = getattr(history, "active_context", None)
        element_id = str(getattr(context, "element_id", "") or "")
        if not element_id:
            return ""
        manager = getattr(self.mw, "selection_manager", None)
        getter = getattr(manager, "get_element_by_id", None)
        element = getter(element_id) if callable(getter) else None
        if element is None or is_geometry_only_selection_area(element):
            return ""
        return element_id

    def canvas_cv_context_annotations(self) -> dict[str, str]:
        """Canvas labels for the exact element currently routed into the CV panel."""

        element_id = self.active_cv_roi_element_id()
        if not element_id:
            return {}
        tooltip = QCoreApplication.translate(
            "CVPanel",
            "Эта область используется как текущая область обработки в панели компьютерного зрения. "
            "Изменение её геометрии влияет на контекст обработки.",
        )
        return {element_id: tooltip}

    def prepare_context_sensitive_operation(self, trigger: str) -> bool:
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            return True
        canvas = getattr(self.mw, "canvas_controller", None)
        finalize = getattr(canvas, "finalize_pending_geometry_edit", None)
        if callable(finalize):
            finalize(trigger=str(trigger or "cv_operation"))
        return True

    def selection_context_impacts(self, element_id: str) -> dict[str, bool]:
        active_cv_element_id = self.active_cv_roi_element_id()
        video = getattr(self, "video_cv_workspace", None)
        return {
            "cv": bool(active_cv_element_id == str(element_id or "")),
            "video_cv": bool(
                video is not None
                and any(
                    (
                        getattr(video, "_seed_bbox", None) is not None,
                        getattr(video, "_analysis_roi", None) is not None,
                        bool(getattr(video, "_exclusion_masks", None)),
                    )
                )
            ),
            "mode_workspaces": bool(active_cv_element_id == str(element_id or "")),
        }

    def on_geometry_edit_pending(self, payload: object) -> None:
        data = dict(payload or {}) if isinstance(payload, dict) else {}
        if data.get("pending") is False:
            clear_context_edit_pending(self)
            return
        subject = getattr(
            getattr(self.mw, "canvas_controller", None), "selection_subject", None
        )
        selected = str(getattr(subject, "id", "") or "")
        if selected and selected == str(data.get("element_id") or ""):
            mark_context_edit_pending(self)

    def on_selection_context_changed(self, payload: object) -> None:
        trials = getattr(self, "frame_trials", None)
        if trials is not None and trials.intercept_context_change():
            return
        data = dict(payload or {}) if isinstance(payload, dict) else {}
        current = SelectionContextToken.from_value(data.get("current"))
        subject = getattr(
            getattr(self.mw, "canvas_controller", None), "selection_subject", None
        )
        selected = str(getattr(subject, "id", "") or "")
        targets = {str(item) for item in data.get("refresh_targets", ())}
        if selected and selected == current.element_id:
            if "cv" in targets:
                self.sync_to_selected_element(
                    selected,
                    stale_policy="clear",
                    refresh_mode_workspaces=False,
                )
            else:
                mark_context_stale(self, "geometry_changed")

        video = getattr(self, "video_cv_workspace", None)
        handler = getattr(video, "handle_selection_context_changed", None)
        if callable(handler):
            handler(refresh="video_cv" in targets)

        if "mode_workspaces" in targets:
            self._refresh_mode_workspaces_for_context("selection_geometry_changed")
        else:
            self._set_mode_workspaces_context_stale(True)

    def on_source_context_changed(self, _source: object) -> None:
        trials = getattr(self, "frame_trials", None)
        if trials is not None and trials.intercept_context_change():
            return
        subject = getattr(
            getattr(self.mw, "canvas_controller", None), "selection_subject", None
        )
        selected = str(getattr(subject, "id", "") or "")
        from screen_selector.cv.context_settings import CVSelectionContextSettings

        settings = CVSelectionContextSettings.load(
            self.context_ports.settings.parameter_store
        )
        if settings.stale_result_policy == "clear":
            self.sync_to_selected_element(
                selected,
                stale_policy="clear",
                refresh_mode_workspaces=False,
            )
        elif selected:
            mark_context_stale(self, "source_changed")
        else:
            self.sync_to_selected_element(
                None,
                stale_policy="clear",
                refresh_mode_workspaces=False,
            )
        self._set_mode_workspaces_context_stale(True)
        video = getattr(self, "video_cv_workspace", None)
        handler = getattr(video, "handle_selection_context_changed", None)
        if callable(handler):
            handler(refresh=False, reason="source_changed")

    def on_timeline_context_changed(self, _payload: object) -> None:
        trials = getattr(self, "frame_trials", None)
        if trials is not None and trials.intercept_context_change():
            return
        subject = getattr(
            getattr(self.mw, "canvas_controller", None), "selection_subject", None
        )
        selected = str(getattr(subject, "id", "") or "")
        from screen_selector.cv.context_settings import CVSelectionContextSettings

        settings = CVSelectionContextSettings.load(
            self.context_ports.settings.parameter_store
        )
        if settings.stale_result_policy == "clear":
            self.sync_to_selected_element(
                selected,
                stale_policy="clear",
                refresh_mode_workspaces=False,
            )
        elif selected:
            mark_context_stale(self, "timeline_changed")
        else:
            self.sync_to_selected_element(
                None,
                stale_policy="clear",
                refresh_mode_workspaces=False,
            )
        self._set_mode_workspaces_context_stale(True)
        video = getattr(self, "video_cv_workspace", None)
        handler = getattr(video, "handle_selection_context_changed", None)
        if callable(handler):
            handler(refresh=False, reason="timeline_changed")

    def reset_project_context(self) -> None:
        trials = getattr(self, "frame_trials", None)
        if trials is not None and trials.viewing:
            trials.leave_preview()
        self.context_ports.history.clear(self)
        self.sync_to_selected_element(
            None,
            stale_policy="clear",
            refresh_mode_workspaces=False,
        )
        video = getattr(self, "video_cv_workspace", None)
        handler = getattr(video, "handle_selection_context_changed", None)
        if callable(handler):
            handler(refresh=True, reason="project_changed")
        self._refresh_mode_workspaces_for_context("project_changed")

    def _mode_workspace_widgets(self) -> tuple[object, ...]:
        return tuple(
            widget
            for widget in (
                getattr(self, "general_image_cv_workspace", None),
                getattr(self, "gui_automation_cv_workspace", None),
                getattr(self, "industrial_cv_workspace", None),
                getattr(self, "uav_cv_workspace", None),
                getattr(self, "ground_robotics_cv_workspace", None),
                getattr(self, "video_cv_workspace", None),
            )
            if widget is not None
        )

    def _set_mode_workspaces_context_stale(self, stale: bool) -> None:
        self._mode_workspaces_context_stale = bool(stale)
        for workspace in self._mode_workspace_widgets():
            setter = getattr(workspace, "setEnabled", None)
            if callable(setter):
                setter(not stale)

    def _refresh_mode_workspaces_for_context(self, context: str) -> None:
        from screen_selector.cv.panel.workspace_refresh import (
            refresh_cv_mode_workspaces,
        )

        failures = refresh_cv_mode_workspaces(self, context=context)
        if failures:
            self._set_mode_workspaces_context_stale(True)
            raise RuntimeError(
                "cv_mode_workspace_context_refresh_failed:" + ",".join(failures)
            )
        self._set_mode_workspaces_context_stale(False)

    def _update_overlay_for_roi(self):
        self.context_ports.overlay.publish(self)

    def _clear_full_image_data(self):
        cvp_overlay.clear_full_image_data(self)

    def _format_metrics_label(self, mode: str) -> str:
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            metrics = dict(getattr(self, "last_metrics", {}) or {})
            status = str(metrics.get("status") or "").strip()
            return f"{mode}: {status}" if status else str(mode or "")
        return cvp_overlay.format_metrics_label(self, mode)

    def clear_overlay(self):
        self.context_ports.overlay.clear(self)

    def toggle_overlay(self, checked: bool):
        cvp_overlay.toggle_overlay(self, checked)

    def activate_pipette(self):
        cvp_segmentation.activate_pipette(self)

    def _on_preview_click(self, event):
        cvp_segmentation.on_preview_click(self, event)

    def _load_presets(self):
        presets_load(self)

    def export_svg(self):
        self.prepare_context_sensitive_operation("export_svg")
        export_svg(self)

    def export_mask_svg(self):
        self.prepare_context_sensitive_operation("export_mask_svg")
        export_mask_svg(self)

    def export_mask_png(self):
        self.prepare_context_sensitive_operation("export_mask_png")
        export_mask_png(self)

    def _update_overlay_if_any(self):
        cvp_overlay.update_overlay_if_any(self)

    def pick_overlay_color(self):
        cvp_overlay.pick_overlay_color(self)

    def reset_params(self):
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            editor = getattr(self, "method_params_editor", None)
            if editor is not None:
                editor.reset_to_defaults()
            return
        cvp_mode.reset_params(self)

    def apply_preset(self, name: str):
        cvp_presets.apply_preset(self, name)

    def retranslate_ui(self):
        delivery_bar = getattr(self, "cv_delivery_bar", None)
        if delivery_bar is not None:
            delivery_bar.retranslate_ui()
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            cvp_translation.retranslate_presentation_panel(self)
            return
        cvp_translation.retranslate_panel(self)
        for workspace in self._mode_workspace_widgets():
            workspace.retranslate_ui()
        cvp_translation.retranslate_selection_context_status(self)

    def save(self):
        try:
            self.prepare_context_sensitive_operation("save_cv_results")
            return save_panel_results(self)
        except Exception as exc:
            notifications.critical(self, self.tr("Ошибка"), str(exc))
            return False

    def save_mask_to_results(self):
        try:
            self.prepare_context_sensitive_operation("save_mask_to_results")
            return save_mask_to_results(self, overwrite=False)
        except Exception as exc:
            notifications.critical(self, self.tr("Ошибка"), str(exc))
            return False

    def can_save_mask_to_results(self) -> bool:
        """Public readiness seam for owner-preserving presentation shells."""

        return bool(self.save_to_results_btn.isEnabled())

    def has_dirty_params(self) -> bool:
        return cvp_params.has_dirty_params(self)

    def apply_or_save_if_dirty(self, parent):
        cvp_params.apply_or_save_if_dirty(self, parent)

    def save_segments_to_results(self):
        self.prepare_context_sensitive_operation("save_segments_to_results")
        return cvp_actions.save_segments_to_results(self)

    def add_elements(self):
        self.prepare_context_sensitive_operation("add_cv_elements")
        cvp_elements.add_elements(self)

    def export_png(self):
        self.prepare_context_sensitive_operation("export_overlay_png")
        export_overlay_png(self)

    def _enable_segment_click_mode(self):
        cv_segmentation.enable_segment_click_mode(self)

    def _disable_segment_click_mode(self):
        cv_segmentation.disable_segment_click_mode(self)

    def is_segment_click_mode(self) -> bool:
        return cv_segmentation.is_segment_click_mode_active(self)

    def handle_canvas_click(
        self, pos_x: int, pos_y: int, ctrl_pressed: bool = False
    ) -> bool:
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            return False
        return handle_existing_result_click(
            self,
            pos_x,
            pos_y,
            ctrl_pressed=ctrl_pressed,
        )

    def handle_armed_point_prompt_click(self, pos_x: int, pos_y: int) -> bool:
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            return False
        controller = getattr(self, "point_prompt_candidate_controller", None)
        return bool(
            controller is not None
            and controller.handle_canvas_click(pos_x, pos_y)
        )

    def handle_canvas_hover(self, pos_x: int, pos_y: int) -> bool:
        if self.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE:
            return False
        return handle_existing_result_hover(self, pos_x, pos_y)

    def eventFilter(self, obj, event):
        if not isinstance(obj, QObject) or not isinstance(event, QEvent):
            return False
        adapter = getattr(self, "point_prompt_panel_adapter", None)
        if adapter is not None:
            if adapter.handle_correction_event(obj, event):
                return True
            if adapter.handle_key_event(event):
                return True
        return cvp_tooltips.event_filter(self, obj, event)

    def set_hover_segment(self, idx):
        cvp_segmentation.set_hover_segment(self, idx)
