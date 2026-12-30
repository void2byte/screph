import logging

from PySide6.QtCore import QCoreApplication, QTimer

from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_NO_PROCESSING,
    UI_MODE_INVALID,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_TO_EFFECTIVE_MODE,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
)
from screen_selector.selector.application.mode_status_hints import mode_status_message
from screen_selector.selector.application.creation_tools import (
    learning_handoff_route_from_properties,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.shared.enums import InteractionMode
from ui_common.interaction_policy import is_simplified_mode

logger = logging.getLogger(__name__)



class SelectionCoordinator:
    def __init__(self, main_window):
        self.mw = main_window
        self.sm = main_window.selection_manager
        self.canvas = main_window.canvas_controller
        self.info = main_window.info_panel_controller
        self.tools = main_window.tools_panel
        self._postprocessed_created_element_id = None
        self._draft_activation_subject = None
        self._draft_activation_error = None

    def activate_object(self, subject: SelectionSubject, *, preserve_cv_draft: bool = False) -> None:
        """Activate a finite owner subject without changing the SelectionSet."""
        if subject.kind not in {SelectionSubjectKind.ELEMENT, SelectionSubjectKind.FEATURE}:
            raise ValueError(QCoreApplication.translate('SelectionCoordinator', "Unsupported activation subject"))
        if preserve_cv_draft:
            reason = self.draft_activation_block_reason()
            if reason:
                raise ValueError(reason)
        previous = self._draft_activation_subject
        previous_error = self._draft_activation_error
        self._draft_activation_subject = subject if preserve_cv_draft else None
        self._draft_activation_error = None
        try:
            # This signal retains the ordinary source, analysis and UI subscribers.
            # The coordinator alone owns the temporary CV synchronization policy.
            unchanged = self.canvas.selection_subject == subject
            self.canvas.set_selection_subject(subject)
            if unchanged:
                self.on_subject_selected(subject)
            if self._draft_activation_error is not None:
                raise RuntimeError(QCoreApplication.translate('SelectionCoordinator', "CV draft activation failed")) from self._draft_activation_error
            if self.canvas.selection_subject != subject:
                raise ValueError(QCoreApplication.translate('SelectionCoordinator', "The active Canvas subject changed during activation"))
        finally:
            self._draft_activation_subject = previous
            self._draft_activation_error = previous_error

    def draft_activation_block_reason(self) -> str:
        """Read owner readiness without finalizing a manual draft or run."""
        panel = self._current_cv_panel()
        jobs = getattr(getattr(panel, "context_ports", None), "jobs", None)
        if bool(getattr(jobs, "is_running", False)):
            return QCoreApplication.translate('SelectionCoordinator', "CV is running; wait before changing its target")
        from screen_selector.selector.ui.canvas.interaction.quick_tools import can_switch_tool

        canvas = self.canvas
        if (canvas._geometry_edit_manager.session is not None
                or not can_switch_tool(canvas, report=False)):
            return QCoreApplication.translate('SelectionCoordinator', "Finish the pending Canvas gesture before activation")
        voice = getattr(getattr(self.mw, "ui_manager", None), "voice_annotation_handler", None)
        if voice is not None and (voice.is_widget_visible() or voice.has_active_session()):
            return QCoreApplication.translate('SelectionCoordinator', "Finish the pending annotation before activation")
        review = getattr(self.tools, "semantic_review_pending", None)
        if callable(review) and review():
            return QCoreApplication.translate('SelectionCoordinator', "Finish the pending semantic review before activation")
        return ""

    def _mark_dirty_for_legacy_host(self) -> None:
        # Canonical canvas mutations already push a project command.  Marking
        # dirty again from this selection/UI coordinator would leave a forced
        # dirty flag after the command itself has been undone.
        if getattr(self.mw, "project_undo_service", None) is None:
            self.mw.mark_dirty()

    def update_after_mode_change(self, new_mode: str):
        if self.tools:
            self.tools.set_current_mode_display(new_mode)
        self.mw.update_status_bar(mode_status_message(new_mode, click_create=self.canvas.click_create))

    def _current_cv_panel(self):
        return getattr(self.mw, "cv_panel_widget", None)

    def _refresh_cv_auto_tune_ui(self) -> None:
        panel = self._current_cv_panel()
        if panel is None:
            return
        try:
            from screen_selector.cv.auto_tune import refresh_panel_auto_tune_ui

            refresh_panel_auto_tune_ui(panel)
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to refresh CV auto-tune UI",
                exc_info=exc,
            )

    def _sync_cv_panel_to_selection(self, element_id: str | None) -> None:
        panel = self._current_cv_panel()
        sync = getattr(panel, "sync_to_selected_element", None) if panel else None
        if not callable(sync):
            if panel is not None and self._draft_activation_subject == self.canvas.selection_subject:
                raise RuntimeError(QCoreApplication.translate('SelectionCoordinator', "The CV context owner is unavailable"))
            return
        requested_id = str(element_id or "")
        cv_element_id = None if self._is_selection_area(requested_id) else element_id
        trials = getattr(panel, "frame_trials", None)
        if trials is not None and trials.intercept_context_change():
            return
        preserve_draft = self._draft_activation_subject == self.canvas.selection_subject
        background = getattr(panel, "background_auto_tune", None)
        if not preserve_draft and background is not None and background.restore_selected():
            return
        try:
            restored = (sync(cv_element_id, preserve_cv_draft=True)
                        if preserve_draft else sync(cv_element_id))
            if preserve_draft:
                return
            deferred = getattr(self.mw, "deferred_cv_binding", None)
            policy = getattr(panel, "automatic_compute", None)
            if (
                not restored
                and cv_element_id
                and deferred is not None
                and deferred.has_binding(cv_element_id)
            ):
                other = deferred.other_mode(cv_element_id)
                if other:
                    # Markup from several CV modes is an ordinary project: select the frame,
                    # say where its processing lives, write no failure to the log.
                    logger.info(
                        "SelectionCoordinator: element id=%s is set up in CV mode %s",
                        requested_id, other,
                    )
                    status = getattr(self.mw, "update_status_bar", None)
                    if callable(status):
                        status(QCoreApplication.translate(
                            "SelectionCoordinator",
                            "Обработка этой рамки настроена в другом режиме CV ({mode}): "
                            "переключите режим CV, чтобы её открыть.",
                        ).format(mode=other))
                elif deferred.restore(cv_element_id) and policy is not None and policy.enabled:
                    policy.request()
        except Exception as exc:
            if preserve_draft:
                raise
            logger.exception(
                "SelectionCoordinator: failed to sync CV panel to element id=%s",
                requested_id,
                exc_info=exc,
            )

    def _safe_get_selected_element_id(self):
        subject = self.canvas.selection_subject
        return subject.id if subject.kind == SelectionSubjectKind.ELEMENT else None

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

    def _auto_apply_future_selection_enabled(self) -> bool:
        try:
            panel = self._current_cv_panel()
            if not panel:
                logger.debug(
                    "SelectionCoordinator: ROI auto-apply skipped because CV panel is unavailable"
                )
                return False
            if is_simplified_mode(getattr(self.mw, "settings_manager", None)):
                return True
            checkbox = getattr(panel, "auto_apply_future_chk", None)
            enabled = bool(checkbox and checkbox.isChecked())
            policy = getattr(panel, "automatic_compute", None)
            recalculate = getattr(panel, "auto_recalculate_result_chk", None)
            enabled = enabled or bool(
                policy is not None
                and policy.enabled
                and recalculate
                and recalculate.isChecked()
            )
            if not enabled:
                logger.debug(
                    "SelectionCoordinator: ROI auto-apply is disabled"
                )
            return enabled
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to determine ROI auto-apply state",
                exc_info=exc,
            )
            return False

    def _switch_to_cv_panel(self) -> bool:
        tabs = getattr(self.mw, "capture_tabs", None)
        roi_page = getattr(self.mw, "cv_panel_scroll", None)
        if tabs is None or roi_page is None:
            logger.warning(
                "SelectionCoordinator: ROI panel is not registered in image work tabs"
            )
            return False
        try:
            index = int(tabs.indexOf(roi_page))
            if index < 0:
                logger.warning(
                    "SelectionCoordinator: ROI panel is missing from image work tabs"
                )
                return False
            tabs.setCurrentIndex(index)
            return True
        except Exception:
            logger.exception("SelectionCoordinator: failed to switch to ROI panel")
            return False

    @staticmethod
    def _run_with_optional_warning_flag(runner, *, force_save: bool) -> None:
        try:
            runner(force_save=force_save, show_warning_dialogs=False, initiator="automatic")
            return
        except TypeError as exc:
            if "show_warning_dialogs" not in str(exc):
                raise
        runner(force_save=force_save)

    def _auto_apply_cv_to_current_selection(self) -> bool:
        panel = self._current_cv_panel()
        if panel is None:
            return False
        if not self._auto_apply_future_selection_enabled():
            return False
        selected_id = self._safe_get_selected_element_id()
        if self._is_selection_area(selected_id):
            logger.info(
                "SelectionCoordinator: CV auto-apply skipped for geometry-only selection area %s",
                selected_id,
            )
            return False

        policy = getattr(panel, "automatic_compute", None)
        simplified = is_simplified_mode(getattr(self.mw, "settings_manager", None))
        if policy is not None and (policy.enabled or simplified):
            # Cost-aware creation computes the configured operation. Parameter
            # search/VLM delegation remain explicit, separately owned actions.
            if not self._is_cv_processing_mode_active():
                return False
            checkbox = getattr(panel, "auto_apply_future_chk", None)
            policy.request(force_save=simplified or bool(checkbox and checkbox.isChecked()))
            return True

        if simplified:
            # Hosts without the debounce owner still use the guarded apply
            # boundary, never the legacy parameter search branch below.
            if not self._is_cv_processing_mode_active():
                return False
            panel.apply(force_save=True, show_warning_dialogs=False, automatic=True)
            return True

        try:
            if not self._switch_to_cv_panel():
                return False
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
            if mode_key == "без обработки":
                logger.info(
                    "SelectionCoordinator: auto-apply skipped because current mode is 'no processing'"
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

            # A new ROI inherits the current operation and parameters. Searching
            # for another method/parameter set is an explicit auto-tune action.
            logger.info(
                "SelectionCoordinator: auto-apply strategy=direct_apply force_save=True element_id=%s",
                selection_guard_id,
            )
            context_getter = getattr(panel, "current_selection_context_token", None)
            created_context = context_getter() if callable(context_getter) else None

            def apply_created_selection():
                if self._safe_get_selected_element_id() != selection_guard_id:
                    return
                if callable(context_getter) and context_getter() != created_context:
                    return
                panel.apply(
                    force_save=True,
                    show_warning_dialogs=False,
                    initiator="automatic",
                )

            QTimer.singleShot(0, apply_created_selection)
            return True
        except Exception:
            logger.exception("SelectionCoordinator: auto-apply failed")
            return False

    def on_element_selected(self, element_id_from_signal):
        self.mw.ui_manager.auto_finalize_if_pending()
        current_mode = self.canvas.get_mode()
        if (
            current_mode == InteractionMode.RELATION
            and self.canvas.is_edge_creation_pending()
        ):
            if (
                element_id_from_signal
                and element_id_from_signal != self.canvas.get_pending_edge_source_id()
            ):
                self.canvas.handle_second_element_selection_for_edge(
                    element_id_from_signal
                )
        else:
            if not (
                current_mode == InteractionMode.RELATION
                and self.canvas.is_edge_creation_pending()
            ):
                self.canvas.set_selection_subject(SelectionSubject.element(element_id_from_signal))
        final_selected_id = self._safe_get_selected_element_id()
        self._refresh_cv_auto_tune_ui()
        self._sync_cv_panel_to_selection(final_selected_id)
        # The render projection carries the CV-context badge.  Publish it only
        # after the CV panel has accepted or rejected the selected element.
        self.canvas.update_view()
        if self.info:
            # Document-change signals own rebuilding rows. A selection only
            # changes focus and details; rebuilding here is O(project size).
            self.info.update_for_new_selection(final_selected_id)
            if (
                final_selected_id
                and final_selected_id == self._postprocessed_created_element_id
            ):
                self._postprocessed_created_element_id = None
            if self._is_selection_area(final_selected_id):
                logger.info(
                    "SelectionCoordinator: selection area selected; image refresh skipped element_id=%s",
                    final_selected_id,
                )
                return
            if final_selected_id:
                logger.info(
                    "SelectionCoordinator: existing element selected; "
                    "image series and CV auto-apply are skipped until explicit user action element_id=%s",
                    final_selected_id,
                )

    def on_subject_selected(self, subject: object) -> None:
        resolved = subject if isinstance(subject, SelectionSubject) else None
        if resolved is not None and resolved == self._draft_activation_subject:
            try:
                self._sync_cv_panel_to_selection(
                    resolved.id if resolved.kind == SelectionSubjectKind.ELEMENT else None
                )
            except Exception as exc:
                # Qt signal delivery does not propagate a Python slot exception
                # to emit(). Return it to the exact synchronous activation owner.
                self._draft_activation_error = exc
                return
            self._refresh_cv_auto_tune_ui()
            self.canvas.update_view()
            if self.info:
                if resolved.kind == SelectionSubjectKind.ELEMENT:
                    self.info.update_for_new_selection(resolved.id)
                else:
                    self.info.update_for_new_feature_selection(resolved.id)
            return
        if resolved is None or resolved.kind == SelectionSubjectKind.NONE:
            self._sync_cv_panel_to_selection(None)
            try:
                self.info.update_for_selection_subject(SelectionSubject.none())
            except Exception:
                logger.debug(
                    "SelectionCoordinator: failed to clear subject selection",
                    exc_info=True,
                )
            try:
                self.canvas.update_view()
            except Exception:
                logger.debug(
                    "SelectionCoordinator: failed to refresh canvas for none subject",
                    exc_info=True,
                )
            return
        if resolved.kind == SelectionSubjectKind.ELEMENT:
            self.on_element_selected(resolved.id or None)
            return
        if resolved.kind == SelectionSubjectKind.FEATURE:
            self._sync_cv_panel_to_selection(None)
            self.mw.ui_manager.auto_finalize_if_pending()
            try:
                self.canvas.update_view()
            except Exception:
                logger.debug(
                    "SelectionCoordinator: failed to refresh canvas for feature selection",
                    exc_info=True,
                )
            self._refresh_cv_auto_tune_ui()
            if self.info:
                self.info.update_for_new_feature_selection(resolved.id or None)
            return
        if resolved.kind == SelectionSubjectKind.EDGE:
            self._sync_cv_panel_to_selection(None)
            self.mw.ui_manager.auto_finalize_if_pending()
            try:
                self.canvas.update_view()
            except Exception:
                logger.debug(
                    "SelectionCoordinator: failed to refresh canvas for edge selection",
                    exc_info=True,
                )
            if self.info:
                self.info.update_for_selection_subject(resolved)
            return
        if resolved.kind == SelectionSubjectKind.MEASUREMENT:
            self._sync_cv_panel_to_selection(None)
            self.mw.ui_manager.auto_finalize_if_pending()
            try:
                self.canvas.set_selection_subject(SelectionSubject.none())
            except Exception:
                logger.debug(
                    "SelectionCoordinator: failed to clear element selection for measurement",
                    exc_info=True,
                )
            try:
                self.canvas.update_view()
            except Exception:
                logger.debug(
                    "SelectionCoordinator: failed to refresh canvas for measurement selection",
                    exc_info=True,
                )
            if self.info:
                self.info.update_for_selection_subject(resolved)
            return

    def on_element_selected_from_panel(self, element_id):
        finalize = getattr(self.canvas, "finalize_pending_geometry_edit", None)
        if callable(finalize):
            # A tree click has not changed GraphManager selection yet, so this
            # is the last safe point to resolve the edited ROI in its original
            # context.
            finalize(trigger="selection_changed")
        self.canvas.set_selection_subject(SelectionSubject.element(element_id))
        self._refresh_cv_auto_tune_ui()
        self._sync_cv_panel_to_selection(element_id)
        self.canvas.update_view_for_selection(element_id)
        if element_id:
            self.info.update_for_new_selection(element_id)
            if self._is_selection_area(element_id):
                logger.info(
                    "SelectionCoordinator: selection area selected from panel; image refresh skipped element_id=%s",
                    element_id,
                )
                return
            logger.info(
                "SelectionCoordinator: existing element selected from panel; "
                "image series and CV auto-apply are skipped until explicit user action element_id=%s",
                element_id,
            )

    def _is_selection_area(self, element_id: str | None) -> bool:
        if not element_id:
            return False
        try:
            return is_selection_area(self.sm.get_element_by_id(element_id))
        except Exception:
            logger.debug(
                "SelectionCoordinator: failed to inspect selection area %s",
                element_id,
                exc_info=True,
            )
            return False

    def on_element_created_on_canvas(self, element_id: str):
        """Handles the creation of a new element on the canvas."""
        self._postprocessed_created_element_id = None
        try:
            self.canvas.set_selection_subject(SelectionSubject.element(element_id))
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to select newly created element %s",
                element_id,
                exc_info=exc,
            )
        # Release a prior frame-test draft before new-region policies inspect the
        # editor or request ordinary processing for this newly created subject.
        panel = self._current_cv_panel()
        trials = getattr(panel, "frame_trials", None) if panel is not None else None
        if trials is not None and trials.pinned:
            self._sync_cv_panel_to_selection(element_id)
        try:
            self.canvas.update_view()
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to refresh canvas after element creation %s",
                element_id,
                exc_info=exc,
            )
        self._refresh_cv_auto_tune_ui()
        self.info.refresh_element_tree()
        self.info.update_for_new_selection(element_id)
        if self._is_selection_area(element_id):
            logger.info(
                "SelectionCoordinator: selection area created; initial image view and CV auto-apply skipped element_id=%s",
                element_id,
            )
            self._postprocessed_created_element_id = element_id
            self._mark_dirty_for_legacy_host()
            return

        # Check whether this is an element from CV segmentation
        is_cv_segment = False
        learning_handoff_route = ""
        try:
            element = self.sm.get_element_by_id(element_id)
            if element and element.name == "CVSegment":
                is_cv_segment = True
            learning_handoff_route = learning_handoff_route_from_properties(
                getattr(element, "properties", {})
            )
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to inspect created element %s for CV segment marker",
                element_id,
                exc_info=exc,
            )

        use_cv = False
        auto_apply_enabled = False
        try:
            panel = self._current_cv_panel()
            mode_text = get_current_algo_mode_key(panel) if panel else ""
            no_processing = mode_text == UI_MODE_TO_EFFECTIVE_MODE[UI_MODE_NO_PROCESSING]
            use_cv = bool(mode_text and not no_processing)
            if learning_handoff_route == "dataset_direct":
                use_cv = False
            auto_apply_enabled = self._auto_apply_future_selection_enabled()
            logger.info(
                "SelectionCoordinator: element_created element_id=%s mode=%s use_cv=%s auto_apply=%s learning_handoff=%s",
                element_id,
                UI_MODE_NO_PROCESSING if no_processing else mode_text,
                use_cv,
                auto_apply_enabled,
                learning_handoff_route,
            )
        except Exception as exc:
            logger.debug(
                "SelectionCoordinator: failed to resolve CV mode during element-created flow",
                exc_info=exc,
            )
            use_cv = False

        agent_admitted = False
        if (not is_cv_segment and not learning_handoff_route and panel is not None
                and getattr(panel, "background_auto_tune", None) is not None):
            from screen_selector.cv.auto_tune.new_region_workflow import capture_new_region, ENABLED
            from screen_selector.cv.auto_tune.ui import _settings_manager_for_panel
            settings = _settings_manager_for_panel(panel)
            if settings is not None and settings.get_setting(ENABLED, False):
                self.info.add_initial_view_for_element_if_needed(element_id)
                try:
                    element = self.sm.get_element_by_id(element_id)
                    agent_admitted = capture_new_region(panel, element_id, getattr(element, "name", element_id))
                except (ValueError, RuntimeError):
                    logger.exception("New ROI agent tuning was not admitted: %s", element_id)

        # For segments (CVSegment) the view is already created in SegmentExtractor,
        # but add_initial_view_for_element_if_needed checks for it and does not create a duplicate
        if is_cv_segment:
            element = self.sm.get_element_by_id(element_id)
            if element and not any(e.annotation == "0" for e in element.image_series):
                self.info.add_initial_view_for_element_if_needed(element_id)
            self._postprocessed_created_element_id = element_id
        elif agent_admitted:
            self._postprocessed_created_element_id = element_id
        elif (
            use_cv
            and auto_apply_enabled
            and self._auto_apply_cv_to_current_selection()
        ):
            self._postprocessed_created_element_id = element_id
        elif learning_handoff_route in {"dataset_direct", "roi_result_to_dataset"}:
            logger.info(
                "SelectionCoordinator: learning handoff keeps the canonical Canvas "
                "source and skips a redundant element crop element_id=%s route=%s",
                element_id,
                learning_handoff_route,
            )
            self._postprocessed_created_element_id = element_id
        else:
            logger.info(
                "SelectionCoordinator: element_created route=initial_view element_id=%s use_cv=%s",
                element_id,
                use_cv,
            )
            self.info.add_initial_view_for_element_if_needed(element_id)
            self._postprocessed_created_element_id = element_id

        self._mark_dirty_for_legacy_host()

    def on_element_changed_on_canvas(self, element_id: str):
        self.info.refresh_element_tree()
        if self._safe_get_selected_element_id() == element_id:
            self.info.update_for_new_selection(element_id)

    def on_element_removed_from_canvas(self, element_id: str):
        self.info.refresh_element_tree()
        if self._safe_get_selected_element_id() is None:
            self.info.update_for_new_selection(None)
            self._sync_cv_panel_to_selection(None)
        self._mark_dirty_for_legacy_host()

    def on_geometry_edit_pending(self, payload: object) -> None:
        panel = self._current_cv_panel()
        handler = getattr(panel, "on_geometry_edit_pending", None) if panel else None
        if callable(handler):
            handler(payload)

    def on_element_geometry_committed(self, payload: object) -> None:
        data = dict(payload or {}) if isinstance(payload, dict) else {}
        panel = self._current_cv_panel()
        handler = getattr(panel, "on_selection_context_changed", None) if panel else None
        if callable(handler):
            handler(data)

        current = dict(data.get("current") or {})
        element_id = str(current.get("element_id") or "")
        capture_controller = getattr(
            self.mw,
            "frame_bound_series_capture_controller",
            None,
        )
        geometry_handler = getattr(capture_controller, "handle_geometry_changed", None)
        if callable(geometry_handler) and element_id:
            geometry_handler(
                element_id,
                geometry_revision=int(current.get("geometry_revision") or 0),
            )

        self.info.refresh_element_tree()
        if self._safe_get_selected_element_id() == element_id:
            self.info.update_for_new_selection(element_id)
