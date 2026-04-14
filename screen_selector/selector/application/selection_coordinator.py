import logging

from PySide6.QtCore import QTimer

from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    UI_MODE_CURSOR_PICK,
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_INVALID,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
)

logger = logging.getLogger(__name__)


class SelectionCoordinator:
    def __init__(self, main_window):
        self.mw = main_window
        self.sm = main_window.selection_manager
        self.canvas = main_window.canvas_controller
        self.info = main_window.info_panel_controller
        self.tools = main_window.tools_panel
        self._postprocessed_created_element_id = None

    def update_after_mode_change(self, new_mode: str):
        if self.tools:
            self.tools.set_current_mode_display(new_mode)
        self.mw.update_status_bar(f"Режим: {new_mode}")

    def _current_cv_panel(self):
        return getattr(self.mw, "cv_panel_widget", None)

    def _safe_get_selected_element_id(self):
        try:
            return self.sm.get_selected_element_id()
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to read selected element id via getter; using attribute fallback",
                exc_info=exc,
            )
            return getattr(self.sm, "selected_element_id", None)

    def _is_cv_processing_mode_active(self) -> bool:
        try:
            panel = self._current_cv_panel()
            if not panel or not hasattr(panel, "mode_box"):
                return False
            ui_mode = get_current_algo_ui_mode(panel)
            mode_key = get_current_algo_mode_key(panel)
            if ui_mode == UI_MODE_INVALID or mode_key == ALGO_MODE_INVALID:
                logger.warning(
                    "SelectionCoordinator: invalid CV mode detected ui_mode=%s mode=%s; auto-apply skipped",
                    ui_mode,
                    mode_key,
                )
                return False
            return mode_key != "без обработки"
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to determine whether CV processing mode is active",
                exc_info=exc,
            )
            return False

    def _should_repeat_auto_tune_for_future_selection(self) -> bool:
        try:
            panel = self._current_cv_panel()
            if not panel:
                logger.debug(
                    "SelectionCoordinator: future auto-tune repeat skipped because CV panel is unavailable"
                )
                return False
            checkbox = getattr(panel, "auto_apply_future_chk", None)
            enabled = bool(checkbox and checkbox.isChecked())
            if not enabled:
                logger.debug(
                    "SelectionCoordinator: future auto-tune repeat skipped because auto_apply_future checkbox is disabled"
                )
            return enabled
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to determine future auto-tune repeat state",
                exc_info=exc,
            )
            return False

    def _switch_to_cv_panel(self) -> None:
        if hasattr(self.mw, "capture_tabs"):
            try:
                self.mw.capture_tabs.setCurrentIndex(1)
            except Exception as exc:
                logger.debug(
                    "SelectionCoordinator: failed to switch to CV panel tab",
                    exc_info=exc,
                )

    @staticmethod
    def _run_with_optional_warning_flag(runner, *, force_save: bool) -> None:
        try:
            runner(force_save=force_save, show_warning_dialogs=False)
            return
        except TypeError as exc:
            if "show_warning_dialogs" not in str(exc):
                raise
        runner(force_save=force_save)

    def _auto_apply_cv_to_current_selection(self) -> bool:
        panel = self._current_cv_panel()
        if panel is None:
            return False

        try:
            self._switch_to_cv_panel()
            if hasattr(panel, "show_overlay_chk"):
                panel.show_overlay_chk.setChecked(True)
            selection_guard_id = self._safe_get_selected_element_id()

            ui_mode = ""
            mode_key = ""
            try:
                ui_mode = str(get_current_algo_ui_mode(panel) or "")
                mode_key = str(get_current_algo_mode_key(panel) or "")
            except Exception as exc:
                logger.debug(
                    "SelectionCoordinator: failed to resolve current CV mode during auto-apply",
                    exc_info=exc,
                )
                ui_mode = ""
                mode_key = ""

            if ui_mode == UI_MODE_INVALID or mode_key == ALGO_MODE_INVALID:
                logger.warning(
                    "SelectionCoordinator: auto-apply skipped because CV mode is invalid ui_mode=%s mode=%s",
                    ui_mode,
                    mode_key,
                )
                return False
            if ui_mode == UI_MODE_CURSOR_PICK or mode_key == "Под курсором":
                logger.info(
                    "SelectionCoordinator: auto-apply skipped because current mode is 'Под курсором'"
                )
                return False
            if mode_key == "без обработки":
                logger.info(
                    "SelectionCoordinator: auto-apply skipped because current mode is 'без обработки'"
                )
                return False

            logger.info(
                "SelectionCoordinator: auto-apply requested element_id=%s ui_mode=%s mode=%s",
                selection_guard_id,
                ui_mode,
                mode_key,
            )

            if ui_mode == UI_MODE_PIPELINE_LINEAR:
                workspace = getattr(panel, "pipeline_editor", None)
                runner = getattr(workspace, "run_linear_pipeline", None)
                if callable(runner):
                    logger.info(
                        "SelectionCoordinator: auto-apply strategy=linear_pipeline force_save=True element_id=%s",
                        selection_guard_id,
                    )
                    QTimer.singleShot(
                        0,
                        lambda runner=runner: self._run_with_optional_warning_flag(
                            runner,
                            force_save=True,
                        ),
                    )
                    return True

            if ui_mode == UI_MODE_PIPELINE_GRAPH:
                workspace = getattr(panel, "pipeline_editor", None)
                runner = getattr(workspace, "run_graph_pipeline", None)
                if callable(runner):
                    logger.info(
                        "SelectionCoordinator: auto-apply strategy=graph_pipeline force_save=True element_id=%s",
                        selection_guard_id,
                    )
                    QTimer.singleShot(
                        0,
                        lambda runner=runner: self._run_with_optional_warning_flag(
                            runner,
                            force_save=True,
                        ),
                    )
                    return True

            auto_tune_async_handler = getattr(panel, "_start_auto_tune_async", None)
            auto_tune_handler = getattr(panel, "_on_auto_tune", None)
            repeat_auto_tune = self._should_repeat_auto_tune_for_future_selection()
            auto_tune_supported = {
                "Edges",
                "Color",
                "Color-KMeans",
                "Text / OCR",
                "Seg-GrabCut",
                "Seg-Watershed",
                "Hough-Lines",
                "Hough-Circles",
                "Contours",
                "Connected-Components",
                "MSER",
            }

            if (
                ui_mode == UI_MODE_SINGLE_METHOD
                and repeat_auto_tune
                and mode_key in auto_tune_supported
            ):
                if callable(auto_tune_async_handler):
                    logger.info(
                        "SelectionCoordinator: auto-apply strategy=auto_tune_async element_id=%s",
                        selection_guard_id,
                    )
                    QTimer.singleShot(
                        0,
                        lambda panel=panel, element_id=selection_guard_id: panel._start_auto_tune_async(
                            selection_guard_id=element_id
                        ),
                    )
                    return True
                if callable(auto_tune_handler):
                    logger.info(
                        "SelectionCoordinator: auto-apply strategy=auto_tune_sync element_id=%s",
                        selection_guard_id,
                    )
                    QTimer.singleShot(0, auto_tune_handler)
                    return True

            logger.info(
                "SelectionCoordinator: auto-apply strategy=direct_apply force_save=True element_id=%s",
                selection_guard_id,
            )
            QTimer.singleShot(
                0,
                lambda panel=panel: panel.apply(
                    force_save=True,
                    show_warning_dialogs=False,
                ),
            )
            return True
        except Exception:
            logger.exception("SelectionCoordinator: auto-apply failed")
            return False

    def on_element_selected(self, element_id_from_signal):
        self.mw.ui_manager.auto_finalize_if_pending()
        current_mode = self.canvas.get_mode()
        if current_mode == "create_edge" and self.canvas.is_edge_creation_pending():
            if (
                element_id_from_signal
                and element_id_from_signal != self.canvas.get_pending_edge_source_id()
            ):
                self.canvas.handle_second_element_selection_for_edge(
                    element_id_from_signal
                )
        else:
            if not (
                current_mode == "create_edge" and self.canvas.is_edge_creation_pending()
            ):
                self.sm.select_element(element_id_from_signal)
        final_selected_id = self.sm.selected_element_id
        self.canvas.update_view()
        if self.info:
            self.info.refresh_element_tree()
            self.info.update_for_new_selection(final_selected_id)
            if (
                final_selected_id
                and final_selected_id == self._postprocessed_created_element_id
            ):
                self._postprocessed_created_element_id = None
            elif final_selected_id and not self._auto_apply_cv_to_current_selection():
                self.info.add_initial_view_for_element_if_needed(final_selected_id)

    def on_element_selected_from_panel(self, element_id):
        self.sm.select_element(element_id)
        self.canvas.update_view_for_selection(element_id)
        if element_id:
            self.info.update_for_new_selection(element_id)
            if not self._auto_apply_cv_to_current_selection():
                self.info.add_initial_view_for_element_if_needed(element_id)

    def on_element_created_on_canvas(self, element_id: str):
        """Обрабатывает создание нового элемента на canvas."""
        self._postprocessed_created_element_id = None
        try:
            self.sm.select_element(element_id)
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to select newly created element %s",
                element_id,
                exc_info=exc,
            )
        try:
            self.canvas.update_view()
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to refresh canvas after element creation %s",
                element_id,
                exc_info=exc,
            )
        self.info.refresh_element_tree()
        self.info.update_for_new_selection(element_id)

        # Проверяем, является ли это элементом из CV сегментации
        is_cv_segment = False
        try:
            element = self.sm.get_element_by_id(element_id)
            if element and element.name == "CVSegment":
                is_cv_segment = True
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to inspect created element %s for CV segment marker",
                element_id,
                exc_info=exc,
            )

        use_cv = False
        try:
            panel = self._current_cv_panel()
            mode_text = get_current_algo_mode_key(panel) if panel else ""
            use_cv = bool(mode_text and mode_text != "без обработки")
            logger.info(
                "SelectionCoordinator: element_created element_id=%s mode=%s use_cv=%s repeat_auto_tune=%s",
                element_id,
                mode_text,
                use_cv,
                self._should_repeat_auto_tune_for_future_selection(),
            )
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to resolve CV mode during element-created flow",
                exc_info=exc,
            )
            use_cv = False

        # Для сегментов (CVSegment) вид уже создан в SegmentExtractor,
        # но add_initial_view_for_element_if_needed проверяет наличие и не создаёт дубликат
        if is_cv_segment:
            element = self.sm.get_element_by_id(element_id)
            if element and not any(e.annotation == "0" for e in element.image_series):
                self.info.add_initial_view_for_element_if_needed(element_id)
            self._postprocessed_created_element_id = element_id
        elif use_cv and self._auto_apply_cv_to_current_selection():
            self._postprocessed_created_element_id = element_id
        else:
            logger.info(
                "SelectionCoordinator: element_created fallback=initial_view element_id=%s use_cv=%s",
                element_id,
                use_cv,
            )
            self.info.add_initial_view_for_element_if_needed(element_id)
            self._postprocessed_created_element_id = element_id

        self.mw.mark_dirty()

    def on_element_changed_on_canvas(self, element_id: str):
        self.info.refresh_element_tree()
        if self._safe_get_selected_element_id() == element_id:
            self.info.update_for_new_selection(element_id)

    def on_element_removed_from_canvas(self, element_id: str):
        self.info.refresh_element_tree()
        if self._safe_get_selected_element_id() is None:
            self.info.update_for_new_selection(None)
        self.mw.mark_dirty()
