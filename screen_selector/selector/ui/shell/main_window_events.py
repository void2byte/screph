"""Event handlers and service operations for MainWindow."""

from ui_common import notifications

import logging

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from screen_selector.selector.ui.shell.window_state import save_window_state

logger = logging.getLogger(__name__)

_CAPTURE_IMPORT_WAIT = "wait"
_CAPTURE_IMPORT_CANCEL = "cancel"
_CAPTURE_IMPORT_STAY = "stay"


def handle_key_press(main_window, event) -> bool:
    """Returns True if the event was fully handled."""
    canvas = getattr(main_window, "canvas_controller", None)
    if canvas is not None:
        from screen_selector.selector.ui.canvas.interaction.quick_tools import (
            handle_key as handle_quick_tool_key,
        )

        if handle_quick_tool_key(canvas, event):
            return True
    document_tool = getattr(canvas, "document_tool_handler", None)
    tool_key_handler = getattr(document_tool, "handle_canvas_key_event", None)
    if callable(tool_key_handler) and tool_key_handler(event):
        return True
    marquee_handler = getattr(canvas, "handle_object_marquee_key_event", None)
    if callable(marquee_handler) and marquee_handler(event):
        return True
    draft_handler = getattr(canvas, "handle_region_draft_key_event", None)
    if callable(draft_handler) and draft_handler(event):
        return True
    if canvas is not None:
        from screen_selector.selector.ui.authoring.frames.keyboard import (handle_key)
        if handle_key(canvas, event):
            return True
        if (
            canvas.view.hasFocus()
            and event.key() == Qt.Key.Key_Delete
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            main_window.action_handler.handle_delete_selected_element()
            event.accept()
            return True
    if event.key() == Qt.Key.Key_Escape and main_window.is_true_fullscreen:
        main_window.toggle_full_screen_mode()
        event.accept()
        return True
    return False


def apply_or_save_dirty_cv_panel(main_window) -> None:
    """Applies unsaved changes of the computer vision panel before the window state changes."""
    try:
        cv_panel = getattr(main_window, "cv_panel_widget", None)
        if cv_panel and hasattr(cv_panel, "apply_or_save_if_dirty"):
            cv_panel.apply_or_save_if_dirty(main_window)
    except Exception:
        pass


def _commit_pending_geometry_before_close(main_window) -> bool:
    canvas = getattr(main_window, "canvas_controller", None)
    finalize = getattr(canvas, "finalize_pending_geometry_edit", None)
    if not callable(finalize):
        return True
    try:
        from screen_selector.selector.ui.dialogs.geometry_change_dialog import (
            GeometryChangeDecision,
        )

        return bool(
            finalize(
                trigger="window_close",
                decision=GeometryChangeDecision(commit=True),
            )
        )
    except Exception:
        logger.exception("Failed to commit pending geometry before close.")
        return False


def _save_failure_detail(data_manager, path: str, fallback: str) -> str:
    diagnostics = getattr(data_manager, "current_save_diagnostics", None)
    if isinstance(diagnostics, dict):
        error = str(diagnostics.get("error") or "").strip()
        if error:
            return f"{fallback}: {path}\n\n{error}"
    return f"{fallback}: {path}"


def _confirm_close_despite_failed_autosave(
    main_window,
    *,
    title: str,
    text: str,
    force_button_text: str,
) -> bool:
    dialog = QMessageBox(main_window)
    dialog.setIcon(QMessageBox.Icon.Critical)
    dialog.setWindowTitle(title)
    dialog.setText(text)
    stay_button = dialog.addButton(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Остаться в приложении",
        ),
        QMessageBox.ButtonRole.RejectRole,
    )
    force_close_button = dialog.addButton(
        force_button_text,
        QMessageBox.ButtonRole.DestructiveRole,
    )
    dialog.setDefaultButton(stay_button)
    dialog.setEscapeButton(stay_button)
    dialog.exec()
    return dialog.clickedButton() == force_close_button


def _ask_pending_capture_import_close_action(main_window, summary: str) -> str:
    dialog = QMessageBox(main_window)
    dialog.setIcon(QMessageBox.Icon.Warning)
    dialog.setWindowTitle(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Загрузка кадров ещё выполняется",
        )
    )
    dialog.setText(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Папка или набор медиафайлов ещё загружается на таймлайн.",
        )
    )
    details = str(summary or "").strip()
    if details:
        dialog.setInformativeText(
            QCoreApplication.translate(
                "SelectorMainWindowEvents",
                "Текущее состояние: {summary}\n\n"
                "Выберите, дождаться завершения загрузки или прервать её перед закрытием.",
            ).format(summary=details)
        )
    else:
        dialog.setInformativeText(
            QCoreApplication.translate(
                "SelectorMainWindowEvents",
                "Выберите, дождаться завершения загрузки или прервать её перед закрытием.",
            )
        )
    wait_button = dialog.addButton(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Дождаться завершения",
        ),
        QMessageBox.ButtonRole.AcceptRole,
    )
    cancel_button = dialog.addButton(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Прервать загрузку и закрыть",
        ),
        QMessageBox.ButtonRole.DestructiveRole,
    )
    stay_button = dialog.addButton(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Остаться в приложении",
        ),
        QMessageBox.ButtonRole.RejectRole,
    )
    dialog.setDefaultButton(wait_button)
    dialog.setEscapeButton(stay_button)
    dialog.exec()
    clicked = dialog.clickedButton()
    if clicked is wait_button:
        return _CAPTURE_IMPORT_WAIT
    if clicked is cancel_button:
        return _CAPTURE_IMPORT_CANCEL
    return _CAPTURE_IMPORT_STAY


def _confirm_close_despite_active_capture_import(main_window, summary: str) -> bool:
    dialog = QMessageBox(main_window)
    dialog.setIcon(QMessageBox.Icon.Critical)
    dialog.setWindowTitle(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Загрузка кадров не остановлена",
        )
    )
    dialog.setText(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Не удалось дождаться или остановить загрузку кадров.",
        )
    )
    details = str(summary or "").strip()
    if details:
        dialog.setInformativeText(
            QCoreApplication.translate(
                "SelectorMainWindowEvents",
                "Текущее состояние: {summary}\n\n"
                "Закрытие продолжится только если вы явно разрешите его.",
            ).format(summary=details)
        )
    stay_button = dialog.addButton(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Остаться в приложении",
        ),
        QMessageBox.ButtonRole.RejectRole,
    )
    force_button = dialog.addButton(
        QCoreApplication.translate(
            "SelectorMainWindowEvents",
            "Закрыть несмотря на загрузку",
        ),
        QMessageBox.ButtonRole.DestructiveRole,
    )
    dialog.setDefaultButton(stay_button)
    dialog.setEscapeButton(stay_button)
    dialog.exec()
    return dialog.clickedButton() == force_button


def _resolve_pending_capture_import_before_close(main_window) -> bool:
    capture_widget = getattr(main_window, "screen_capture_widget", None)
    has_pending = (
        getattr(capture_widget, "has_pending_media_import", None)
        if capture_widget is not None
        else None
    )
    if not callable(has_pending) or not bool(has_pending()):
        return True

    summary_getter = getattr(capture_widget, "pending_media_import_summary", None)
    summary = summary_getter() if callable(summary_getter) else ""
    logger.warning(
        "Close requested while capture media import is active: %s",
        summary or "<no summary>",
    )

    while True:
        action = _ask_pending_capture_import_close_action(main_window, summary)
        if action == _CAPTURE_IMPORT_STAY:
            logger.info("Close cancelled while capture media import is active.")
            return False
        if action == _CAPTURE_IMPORT_WAIT:
            waiter = getattr(
                capture_widget,
                "wait_for_pending_media_import_before_close",
                None,
            )
            if callable(waiter) and bool(waiter(timeout_ms=60_000)):
                logger.info("Capture media import finished before close.")
                return True
            latest_summary = summary_getter() if callable(summary_getter) else summary
            summary = latest_summary or summary
            logger.error(
                "Capture media import did not finish before close: %s",
                summary or "<no summary>",
            )
            continue
        if action == _CAPTURE_IMPORT_CANCEL:
            canceller = getattr(
                capture_widget,
                "cancel_pending_media_import_before_close",
                None,
            )
            if callable(canceller) and bool(canceller(timeout_ms=5_000)):
                logger.info("Capture media import cancelled before close.")
                return True
            latest_summary = summary_getter() if callable(summary_getter) else summary
            summary = latest_summary or summary
            logger.error(
                "Capture media import cancellation failed before close: %s",
                summary or "<no summary>",
            )
            return _confirm_close_despite_active_capture_import(main_window, summary)


def handle_close_event(main_window, event) -> None:
    """Own one close transaction across nested import/save event loops."""
    if getattr(main_window, "_selector_close_accepted", False):
        event.accept()
        return
    if getattr(main_window, "_selector_closing", False):
        event.ignore()
        return
    main_window._selector_closing = True
    try:
        _handle_close_event(main_window, event)
    finally:
        main_window._selector_closing = False


def _handle_close_event(main_window, event) -> None:
    """Centralized handling of MainWindow closing."""
    logger.info("Request to close MainWindow.")
    if getattr(main_window, "_selector_close_accepted", False):
        event.accept()
        return

    closing_for_update = bool(getattr(main_window, "_closing_for_update", False))
    force_close_without_selector_autosave = False

    if not _resolve_pending_capture_import_before_close(main_window):
        event.ignore()
        return

    if not _commit_pending_geometry_before_close(main_window):
        notifications.critical(
            main_window,
            QCoreApplication.translate(
                "SelectorMainWindowEvents",
                "Ошибка автосохранения",
            ),
            QCoreApplication.translate(
                "SelectorMainWindowEvents",
                "Не удалось подтвердить изменённую геометрию рамки. "
                "Окно останется открытым, чтобы изменения не были потеряны.",
            ),
        )
        event.ignore()
        return

    apply_or_save_dirty_cv_panel(main_window)

    frame_service = getattr(main_window, "frame_service", None)
    if frame_service is not None:
        frame_service.cancel_pending_capture()

    if not closing_for_update:
        try:
            capture_widget = getattr(main_window, "screen_capture_widget", None)
            saver = (
                getattr(capture_widget, "auto_save_recording_before_close", None)
                if capture_widget is not None
                else None
            )
            if callable(saver):
                enabled_getter = getattr(main_window, "isEnabled", None)
                was_enabled = enabled_getter() if callable(enabled_getter) else None
                if was_enabled is not None:
                    main_window.setEnabled(False)
                try:
                    ok, capture_autosave_path = saver()
                finally:
                    if was_enabled is not None:
                        main_window.setEnabled(was_enabled)
                if not ok:
                    raise RuntimeError(str(capture_autosave_path or "unknown error"))
                if capture_autosave_path:
                    logger.info(
                        "Capture recording autosaved before close: %s",
                        capture_autosave_path,
                    )
        except Exception as exc:
            logger.exception("Capture autosave before close failed")
            force_close_without_capture_autosave = _confirm_close_despite_failed_autosave(
                main_window,
                title=QCoreApplication.translate(
                    "SelectorMainWindowEvents",
                    "Ошибка автосохранения записи",
                ),
                text=(
                    QCoreApplication.translate(
                        "SelectorMainWindowEvents",
                        "Не удалось автосохранить запись экрана перед закрытием.\n"
                        "Чтобы не потерять запись, можно остаться в приложении "
                        "и сохранить ее вручную.\n\n{error}"
                    ).format(error=str(exc))
                ),
                force_button_text=QCoreApplication.translate(
                    "SelectorMainWindowEvents",
                    "Закрыть без сохранения записи",
                ),
            )
            if not force_close_without_capture_autosave:
                event.ignore()
                return
            logger.error(
                "The user closed the window despite a capture autosave error; "
                "the unsaved screen recording will be lost."
            )

    capture_widget = getattr(main_window, "screen_capture_widget", None)
    has_capture_state = callable(getattr(capture_widget, "get_project_timeline_state", None))
    # Selection and an explicitly emptied timeline need not dirty Canvas markup.
    # Stop/drain above must precede the snapshot, including action sidecars.
    startup_pending = bool(getattr(frame_service, "startup_pending", False))
    if not closing_for_update and not startup_pending and (
        bool(getattr(main_window, "unsaved_changes", False)) or has_capture_state
    ):
        try:
            canvas = getattr(main_window, "canvas_controller", None)
            data_manager = getattr(canvas, "data_manager", None) if canvas else None
            if data_manager is None or not hasattr(data_manager, "save_auto_save_now"):
                raise RuntimeError("DataManager.save_auto_save_now is not available.")
            ok, autosave_path = data_manager.save_auto_save_now(skip_unchanged=True)
            if not ok:
                raise RuntimeError(
                    _save_failure_detail(
                        data_manager,
                        str(autosave_path),
                        "autosave write returned false",
                    )
                )
            logger.info("Selector autosave is current before close: %s", autosave_path)
        except Exception as exc:
            logger.exception("Selector autosave before close failed")
            force_close_without_selector_autosave = _confirm_close_despite_failed_autosave(
                main_window,
                title=QCoreApplication.translate(
                    "SelectorMainWindowEvents",
                    "Ошибка автосохранения",
                ),
                text=(
                    QCoreApplication.translate(
                        "SelectorMainWindowEvents",
                        "Не удалось автосохранить проект перед закрытием.\n"
                        "Чтобы не потерять изменения, можно остаться в приложении "
                        "и сохранить проект вручную.\n\n{error}"
                    ).format(error=str(exc))
                ),
                force_button_text=QCoreApplication.translate(
                    "SelectorMainWindowEvents",
                    "Закрыть без сохранения проекта",
                ),
            )
            if not force_close_without_selector_autosave:
                event.ignore()
                return
            logger.error(
                "The user closed the window despite a selector autosave error; "
                "unsaved project changes will be lost."
            )

    if closing_for_update:
        logger.info(
            "MainWindow is closing for update; skipping unsaved changes prompt."
        )
        event.accept()
    else:
        if force_close_without_selector_autosave:
            logger.info(
                "The user has already allowed closing without a successful project autosave."
            )
        elif main_window.unsaved_changes:
            logger.info("Autosave written successfully; closing without another confirmation.")
        else:
            logger.info("No unsaved changes. Exiting.")
        event.accept()

    if event.isAccepted():
        from application_plugins.workspace_host import close_workspace_plugins
        roots = [main_window, getattr(main_window, "screen_capture_widget", None),
                 getattr(main_window, "cv_panel_widget", None),
                 getattr(main_window, "learning_workspace", None)]
        hosts = [getattr(root, "workspace_plugin_host", None) for root in roots if root is not None]
        if not close_workspace_plugins(main_window, event, hosts=hosts):
            return
        # Publish retirement only after every cancellable save/import check.
        # Reentrant Close and delayed tray/startup work must not reuse this UI.
        main_window._selector_close_accepted = True
        try:
            chat_tab = getattr(main_window, "agent_chat_tab", None)
            if chat_tab is not None:
                chat_tab.close_chats()
        except Exception:
            logger.exception("Failed to close the agent chats on close")
        try:
            main_window.disconnect_voice_annotation_signals()
        except Exception:
            logger.exception("Failed to disable voice annotation on close")
        canvas = getattr(main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None)
        stop_auto_save = getattr(data_manager, "stop_auto_save", None)
        if callable(stop_auto_save):
            try:
                stop_auto_save()
            except Exception:
                logger.exception("Failed to stop autosave on close")
        try:
            learning_workspace = getattr(main_window, "learning_workspace", None)
            shutdown_learning = getattr(learning_workspace, "shutdown", None)
            if callable(shutdown_learning):
                shutdown_learning()
                logger.info("Learning workspace resources cleaned up.")
        except Exception:
            logger.exception("Failed to clean up Learning workspace on close")
        presentations = getattr(main_window, "timeline_presentations", None)
        if presentations is not None:
            presentations.cleanup()
        frame_markup = getattr(main_window, "frame_markup_highlight", None)
        if frame_markup is not None:
            frame_markup.cleanup()
        markup_crop = getattr(main_window, "markup_crop_view", None)
        if markup_crop is not None:
            markup_crop.cleanup()
        markup_snapshot = getattr(main_window, "timeline_markup_snapshot", None)
        if markup_snapshot is not None:
            markup_snapshot.cleanup()
        companion = getattr(main_window, "canvas_companion", None)
        if companion is not None:
            companion.cleanup()
        map_layer = getattr(main_window, "canvas_map_layer", None)
        if map_layer is not None:
            map_layer.cleanup()
        project_map = getattr(canvas, "project_map", None)
        if project_map is not None:
            project_map.cleanup()
        try:
            cv_panel = getattr(main_window, "cv_panel_widget", None)
            shutdown_cv_panel = getattr(cv_panel, "shutdown", None)
            if callable(shutdown_cv_panel):
                shutdown_cv_panel()
                logger.info("CVPanel resources cleaned up.")
        except Exception:
            logger.exception("Failed to clean up CVPanel on close")
        if main_window.ui_manager:
            try:
                main_window.ui_manager.cleanup_resources()
                logger.info("UIManager resources cleaned up.")
            except Exception:
                logger.exception("Failed to clean up UIManager on close")
        try:
            capture_widget = getattr(main_window, "screen_capture_widget", None)
            if capture_widget is not None and hasattr(capture_widget, "cleanup"):
                capture_widget.cleanup()
                logger.info("ScreenCaptureWidget resources cleaned up.")
        except Exception:
            logger.exception("Failed to clean up ScreenCaptureWidget on close")
        try:
            save_window_state(main_window)
        except Exception:
            logger.exception(
                "Failed to save the MainWindow state on close"
            )


def reset_panels_and_managers(main_window) -> None:
    """Resets the state of Canvas and the panels before loading a new project."""
    main_window.selection_manager.clear_selection()
    main_window.selection_manager.elements.clear()
    main_window.selection_manager.next_id_counter = 1

    main_window.canvas_controller.clear_canvas_and_elements()
    main_window.info_panel_controller.clear_all_displays()
    main_window.info_panel_controller.refresh_element_tree()


def refresh_ui(main_window) -> None:
    """Updates the main UI views after data changes."""
    logger.debug(
        "MainWindow.update_ui() called; updating the tree and Canvas."
    )
    main_window.info_panel_controller.refresh_element_tree()
    main_window.canvas_controller.update_view()


def refresh_after_project_load(main_window) -> None:
    """Updates the panels after the project is fully loaded."""
    logger.info("MainWindow: Handling the project_data_loaded signal.")

    if main_window.info_panel_controller:
        logger.debug("MainWindow: Clearing and updating InfoPanel.")
        main_window.info_panel_controller.clear_all_displays()
        main_window.info_panel_controller.refresh_element_tree()
    else:
        logger.warning(
            "MainWindow: InfoPanelController not found, information panel not updated."
        )

    if main_window.canvas_controller:
        logger.debug("MainWindow: Request to update CanvasView.")
        main_window.canvas_controller.update_view()
    else:
        logger.warning("MainWindow: CanvasController not found, Canvas not updated.")

    cv_panel = getattr(main_window, "cv_panel_widget", None)
    reset_context = getattr(cv_panel, "reset_project_context", None)
    if callable(reset_context):
        reset_context()
    elif cv_panel is not None:
        logger.error("CVPanel does not provide reset_project_context after project load.")

    sequence_workspace = getattr(main_window, "sequence_workspace", None)
    invalidate_sequence_context = getattr(
        sequence_workspace,
        "invalidate_host_context",
        None,
    )
    if callable(invalidate_sequence_context):
        invalidate_sequence_context()

    logger.info("MainWindow: UI update after project loading finished.")
