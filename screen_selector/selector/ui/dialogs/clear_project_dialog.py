"""Explicit, modeless confirmation for the two project reset scopes."""

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QMessageBox

from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from screen_selector.selector.application import project_lifecycle_service


class ClearProjectDialog(QMessageBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("clearCurrentProjectDialog")
        self.setIcon(QMessageBox.Icon.Warning)
        self.markup_button = self.addButton("", QMessageBox.ButtonRole.DestructiveRole)
        self.markup_button.setObjectName("clearProjectMarkupButton")
        self.all_button = self.addButton("", QMessageBox.ButtonRole.DestructiveRole)
        self.all_button.setObjectName("clearProjectAllButton")
        self.cancel_button = self.addButton(QMessageBox.StandardButton.Cancel)
        self.setDefaultButton(self.cancel_button)
        self.setEscapeButton(self.cancel_button)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Очистить текущий проект?"))
        self.setText(
            self.tr(
                "Будут удалены области, признаки, связи, результаты CV и история действий текущего проекта."
            )
        )
        self.setInformativeText(
            self.tr(
                "Можно оставить изображение и таймлайн для новой разметки или очистить всё. Автосохранение будет обновлено. Сохранённые файлы проектов и датасеты Learning не удаляются."
            )
        )
        self.markup_button.setText(self.tr("Очистить разметку"))
        self.all_button.setText(self.tr("Очистить всё"))
        self.cancel_button.setText(self.tr("Отмена"))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


@dataclass(frozen=True)
class _TimelineIdentity:
    capture: int
    manager: int
    timeline_id: str
    timeline_revision: int
    source_generation: int
    current_frame: int
    frame_count: int
    source_ref: str
    frame_ref: str


def _timeline_identity(window) -> _TimelineIdentity | None:
    capture = getattr(window, "screen_capture_widget", None)
    controller = getattr(capture, "controller", None)
    manager = getattr(getattr(controller, "model", None), "frame_manager", None)
    if manager is None:
        return None
    source_ref = frame_ref = ""
    if capture.get_frame_count() > 0:
        ref = manager.timeline_mapping_service().resolve_placement(manager.current_frame).source_frame_ref
        source_ref = f"{ref.asset_id}@{ref.asset_revision_id}"
        ordinal = ref.source_frame_ordinal
        frame_ref = f"{source_ref}:{'' if ordinal is None else int(ordinal)}"
    return _TimelineIdentity(
        capture=id(capture), manager=id(manager),
        timeline_id=manager.timeline_id, timeline_revision=manager.timeline_revision,
        source_generation=manager.external_source_generation,
        current_frame=manager.current_frame, frame_count=capture.get_frame_count(),
        source_ref=source_ref, frame_ref=frame_ref,
    )


def _source_identity(canvas, timeline: _TimelineIdentity | None) -> tuple:
    source = getattr(canvas, "image_source", None)
    revision = getattr(canvas, "source_revision", 0)
    if source is None:
        pixmap = getattr(canvas, "base_pixmap", None)
        pixels = QImage(pixmap.toImage()) if pixmap is not None else None
        return (revision, pixels)
    context = source.context
    preview = context.metadata.get("preview_timeline_context", {})
    if (
        timeline is not None and timeline.source_ref
        and preview.get("timeline_id") == timeline.timeline_id
        and preview.get("timeline_revision") == timeline.timeline_revision
        and preview.get("frame_index") == timeline.current_frame
        and preview.get("source_ref") == source.source_ref == timeline.source_ref
        and preview.get("frame_ref") == source.frame_ref == timeline.frame_ref
    ):
        # The bridge can republish this same selected frame with a new Canvas
        # revision. Exact timeline identity and pixels still authorize clearing.
        revision = None
    return (
        revision, source.source_ref, source.frame_ref, QImage(source.image),
        dict(context.capture_origin), dict(context.raw_size_px), context.device_pixel_ratio,
    )


def _project_identity(handler) -> tuple:
    window = handler.main_window_ref
    canvas = window.canvas_controller
    manager = canvas.data_manager
    timeline = _timeline_identity(window)
    return (
        id(canvas),
        getattr(canvas, "_project_generation", 0),
        manager.current_project_id,
        canvas.current_project_file_path,
        timeline,
        _source_identity(canvas, timeline),
    )


def confirm_clear_current_project(handler) -> None:
    existing = getattr(handler, "_clear_project_dialog", None)
    if existing is not None:
        existing.raise_()
        existing.activateWindow()
        return
    identity = _project_identity(handler)
    window = handler.main_window_ref
    dialog = ClearProjectDialog(window)
    handler._clear_project_dialog = dialog

    def finished(_result: int) -> None:
        handler._clear_project_dialog = None
        clicked = dialog.clickedButton()
        if clicked not in (dialog.markup_button, dialog.all_button):
            return
        if identity != _project_identity(handler):
            window.update_status_bar(
                QCoreApplication.translate(
                    "ClearProjectDialog",
                    "Проект изменился. Откройте диалог очистки заново.",
                )
            )
            return
        project_lifecycle_service.clear_current_project(
            handler,
            preserve_source=clicked is dialog.markup_button,
        )

    def release_dialog() -> None:
        if getattr(handler, "_clear_project_dialog", None) is dialog:
            handler._clear_project_dialog = None

    dialog.destroyed.connect(release_dialog)
    show_non_blocking_dialog(dialog, owner=window, on_finished=finished)
