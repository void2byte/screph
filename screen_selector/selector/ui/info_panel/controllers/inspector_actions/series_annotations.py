"""Series annotations.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.application.annotation_requirement_policy import (
    TARGET_KIND_CV_RUN,
    TARGET_KIND_EDGE,
    TARGET_KIND_ELEMENT,
    TARGET_KIND_FEATURE,
    TARGET_KIND_FEATURE_MATCH,
    TARGET_KIND_IMAGE_SERIES_ENTRY,
)
from screen_selector.selector.application.annotation_targets import (
    AnnotationTargetProxy,
    parse_annotation_target_ref,
)
from screen_selector.selector.application.image_series_annotation_targets import (
    ensure_image_series_annotation_target_id,
    find_image_series_annotation_target,
    refresh_image_series_annotation_state,
)
from screen_selector.selector.domain.models import (
    Edge,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.ui.info_panel.series_cards import (
    build_image_series_cards,
    build_output_tiles_for_entry,
)
from ui_common.voice_input import VoiceInputRow

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from . import history


def resolve_annotation_target(controller: InfoPanelController, target_id: str | None):
    ref = parse_annotation_target_ref(target_id)
    if ref is not None:
        if ref.target_kind == TARGET_KIND_IMAGE_SERIES_ENTRY:
            return find_image_series_annotation_target(
                controller._all_elements(),
                ref.target_id,
            )
        if ref.target_kind == TARGET_KIND_EDGE:
            edge = controller._edges_map().get(ref.target_id)
            if not isinstance(edge, Edge):
                return None
            return AnnotationTargetProxy(
                id=str(target_id or ""),
                target_kind=TARGET_KIND_EDGE,
                target_id=edge.id,
                description_human=str(edge.description or ""),
            )
        if ref.target_kind == TARGET_KIND_CV_RUN:
            note = controller._cv_run_human_note_by_run_id(ref.target_id)
            return AnnotationTargetProxy(
                id=str(target_id or ""),
                target_kind=TARGET_KIND_CV_RUN,
                target_id=ref.target_id,
                description_human=note,
            )
        if ref.target_kind == TARGET_KIND_FEATURE:
            return controller._features_map().get(ref.target_id)
        if ref.target_kind == TARGET_KIND_FEATURE_MATCH:
            return controller._feature_matches_map().get(ref.target_id)
        if ref.target_kind == TARGET_KIND_ELEMENT:
            return controller.selection_manager.get_element_by_id(ref.target_id)
        return None

    if not str(target_id or "").strip().startswith("imgseries_"):
        return None
    return find_image_series_annotation_target(controller._all_elements(), target_id)


def is_image_series_annotation_target_id(
    controller: InfoPanelController, target_id: str | None
) -> bool:
    ref = parse_annotation_target_ref(target_id)
    if ref is not None and ref.target_kind != TARGET_KIND_IMAGE_SERIES_ENTRY:
        return False
    return controller.resolve_annotation_target(target_id) is not None


def update_annotation_target(
    controller: InfoPanelController, target_id: str, new_text: str
) -> bool:
    ref = parse_annotation_target_ref(target_id)
    if ref is None:
        if controller.is_image_series_annotation_target_id(target_id):
            return controller.update_image_series_annotation_by_target_id(
                target_id,
                new_text,
            )
        return False

    text = str(new_text or "").strip()
    if ref.target_kind == TARGET_KIND_IMAGE_SERIES_ENTRY:
        return controller.update_image_series_annotation_by_target_id(
            ref.target_id,
            text,
        )
    if ref.target_kind == TARGET_KIND_EDGE:
        if ref.target_id not in controller._edges_map():
            return False
        controller.update_edge_description(ref.target_id, text)
        return True
    if ref.target_kind == TARGET_KIND_CV_RUN:
        return controller.update_cv_run_human_note_by_run_id(ref.target_id, text)
    if ref.target_kind == TARGET_KIND_FEATURE_MATCH:
        controller.update_feature_match_description(ref.target_id, text)
        return True
    if ref.target_kind == TARGET_KIND_FEATURE:
        controller.update_feature_description(ref.target_id, text)
        return True
    if ref.target_kind == TARGET_KIND_ELEMENT:
        controller.update_element_main_annotation(ref.target_id, text)
        return True
    return False


def update_image_series_annotation_by_target_id(
    controller: InfoPanelController,
    target_id: str,
    new_text: str,
) -> bool:
    target = controller.resolve_annotation_target(target_id)
    return bool(
        controller._run_canvas_element_mutation(
            ((target.element_id,) if target is not None else ()),
            lambda: controller._update_image_series_annotation_without_history(
                target_id,
                new_text,
            ),
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить аннотацию image series"),
        )
    )


def update_image_series_annotation_without_history(
    controller: InfoPanelController,
    target_id: str,
    new_text: str,
) -> bool:
    target = controller.resolve_annotation_target(target_id)
    if target is None:
        return False
    text = str(new_text or "").strip()
    target.entry.annotation = text
    refresh_image_series_annotation_state(target.entry, origin="voice")
    try:
        element = controller.selection_manager.get_element_by_id(target.element_id)
    except Exception:
        element = None
    if element is not None:
        try:
            element.image_series.sort(
                key=lambda entry: (
                    entry.annotation.isdigit(),
                    (
                        int(entry.annotation)
                        if entry.annotation.isdigit()
                        else float("inf")
                    ),
                    entry.annotation,
                )
            )
        except Exception:
            pass
        if controller.current_selected_element_id == target.element_id:
            controller._update_view_for_selected_element(target.element_id)
    history.mark_dirty_for_legacy_host(controller)
    canvas = getattr(controller.main_window, "canvas_controller", None)
    data_manager = getattr(canvas, "data_manager", None) if canvas else None
    if data_manager and hasattr(data_manager, "trigger_auto_save"):
        data_manager.trigger_auto_save()
    logger.info(
        "Image series annotation updated for target %s: %s...",
        target_id,
        text[:30],
    )
    return True


def find_series_entry(
    controller: InfoPanelController,
    element: ScreenElement,
    entry_ref,
) -> Optional[ImageAnnotationEntry]:
    if element is None:
        return None
    ref_payload = entry_ref if isinstance(entry_ref, dict) else {}
    target_run_id = str(ref_payload.get("cv_run_id") or "").strip()
    target_path = str(ref_payload.get("image_path") or entry_ref or "").strip()
    target_artifact_ref = str(
        ref_payload.get("artifact_ref") or ref_payload.get("ref") or ""
    ).strip()
    target_annotation_id = str(ref_payload.get("annotation_target_id") or "").strip()

    for entry in getattr(element, "image_series", []) or []:
        entry_target_id = ensure_image_series_annotation_target_id(
            getattr(element, "id", ""),
            entry,
        )
        entry_run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
        entry_path = str(getattr(entry, "image_path", "") or "").strip()
        resolved_path = controller._resolve_image_series_path(entry_path)
        if target_annotation_id and entry_target_id == target_annotation_id:
            return entry
        if target_run_id and entry_run_id == target_run_id:
            return entry
        if (
            target_artifact_ref
            and target_artifact_ref in controller._entry_artifact_refs(entry)
        ):
            return entry
        if target_path and (entry_path == target_path or resolved_path == target_path):
            return entry
        if target_path and controller._entry_resolved_path(entry) == target_path:
            return entry
    return None


def _build_output_tiles_for_entry(
    controller: InfoPanelController,
    entry: ImageAnnotationEntry,
) -> list[dict]:
    return build_output_tiles_for_entry(entry, controller._resolve_image_series_path)


def _build_image_series_cards(
    controller: InfoPanelController, element: ScreenElement
) -> list[dict]:
    for entry in list(getattr(element, "image_series", []) or []):
        ensure_image_series_annotation_target_id(getattr(element, "id", ""), entry)
        refresh_image_series_annotation_state(entry)
    return build_image_series_cards(
        list(getattr(element, "image_series", []) or []),
        controller._resolve_image_series_path,
    )


def on_edit_image_annotation(controller: InfoPanelController, entry_ref):
    """Opens the image annotation editing dialog with VA support."""
    if not controller.current_selected_element_id:
        return

    element = controller.selection_manager.get_element_by_id(
        controller.current_selected_element_id
    )
    if not element:
        return

    target_entry = controller._find_series_entry(element, entry_ref)

    if not target_entry:
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Ошибка"),
            QCoreApplication.translate(
                "InfoPanelController", "Запись для редактирования не найдена."
            ),
        )
        return

    # Create a custom dialog with VA
    dialog = QDialog(controller.view)
    dialog.setWindowTitle(
        QCoreApplication.translate("InfoPanelController", "Аннотация к изображению")
    )
    dialog.setMinimumSize(400, 300)

    layout = QVBoxLayout(dialog)

    layout.addWidget(
        QLabel(QCoreApplication.translate("InfoPanelController", "Введите аннотацию:"))
    )

    text_edit = QTextEdit(dialog)
    text_edit.setPlainText(target_entry.annotation)
    voice_row = controller._voice_text_input_row(
        text_edit,
        tooltip=QCoreApplication.translate(
            "InfoPanelController", "Ввести аннотацию изображения голосом"
        ),
        accessible_name=QCoreApplication.translate(
            "InfoPanelController", "Голосовой ввод аннотации изображения"
        ),
        parent=dialog,
    )
    layout.addWidget(voice_row)

    # OK/Cancel buttons
    button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    button_box.accepted.connect(dialog.accept)
    button_box.rejected.connect(dialog.reject)
    layout.addWidget(button_box)

    if dialog.exec() == QDialog.Accepted:
        new_text = text_edit.toPlainText()
        if target_entry.annotation != new_text:
            history_gateway, history_canvas, history_before = (
                controller._capture_canvas_project_history_boundary()
            )
            target_entry.annotation = new_text.strip()
            refresh_image_series_annotation_state(target_entry, origin="manual")
            # Sorting
            element.image_series.sort(
                key=lambda e: (
                    e.annotation.isdigit(),
                    int(e.annotation) if e.annotation.isdigit() else float("inf"),
                    e.annotation,
                )
            )
            # Update the UI
            controller._update_view_for_selected_element(element.id)
            history_recorded = controller._record_canvas_project_history_boundary(
                history_gateway,
                history_canvas,
                history_before,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить аннотацию изображения"),
            )
            if controller.main_window and not history_recorded:
                controller.main_window.mark_dirty()
            logger.info(
                "Image annotation updated: chars=%d",
                len(new_text),
            )


def on_edit_cv_run_note(controller: InfoPanelController, entry_ref):
    if not controller.current_selected_element_id:
        return

    element = controller.selection_manager.get_element_by_id(
        controller.current_selected_element_id
    )
    if not element:
        return

    target_entry = controller._find_series_entry(element, entry_ref)
    if not target_entry:
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Ошибка"),
            QCoreApplication.translate(
                "InfoPanelController", "Запись для редактирования не найдена."
            ),
        )
        return

    dialog = QDialog(controller.view)
    dialog.setWindowTitle(
        QCoreApplication.translate("InfoPanelController", "Заметка CV run")
    )
    dialog.setMinimumSize(420, 240)

    layout = QVBoxLayout(dialog)
    layout.addWidget(
        QLabel(QCoreApplication.translate("InfoPanelController", "Заметка к CV run:"))
    )

    text_edit = QTextEdit(dialog)
    text_edit.setPlainText(controller._entry_cv_run_human_note(target_entry))
    layout.addWidget(
        controller._voice_text_input_row(
            text_edit,
            tooltip=QCoreApplication.translate(
                "InfoPanelController", "Ввести заметку CV run голосом"
            ),
            accessible_name=QCoreApplication.translate(
                "InfoPanelController", "Голосовой ввод заметки CV run"
            ),
            parent=dialog,
        )
    )

    button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    button_box.accepted.connect(dialog.accept)
    button_box.rejected.connect(dialog.reject)
    layout.addWidget(button_box)

    if dialog.exec() != QDialog.Accepted:
        return

    new_text = text_edit.toPlainText().strip()

    def apply_cv_run_note() -> bool:
        changed = controller._update_cv_run_human_note(
            element,
            target_entry,
            new_text,
        )
        if changed:
            history.mark_dirty_for_legacy_host(controller)
        return changed

    if controller._run_canvas_element_mutation(
        (element.id,),
        apply_cv_run_note,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить заметку CV run"),
    ):
        controller._update_view_for_selected_element(element.id)
        canvas = getattr(controller.main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None) if canvas else None
        if data_manager and hasattr(data_manager, "trigger_auto_save"):
            data_manager.trigger_auto_save()


def voice_text_input_row(
    controller: InfoPanelController,
    editor: QTextEdit,
    *,
    tooltip: str,
    accessible_name: str,
    parent: QWidget,
) -> VoiceInputRow:
    row = VoiceInputRow(
        editor,
        tooltip=tooltip,
        accessible_name=accessible_name,
        parent=parent,
    )
    row.requested.connect(
        controller.main_window.ui_manager.start_text_dictation_for_editor
    )
    return row


def entry_cv_run_human_note(
    controller: InfoPanelController, entry: ImageAnnotationEntry
) -> str:
    metadata = getattr(entry, "cv_metadata", {}) or {}
    if not isinstance(metadata, dict):
        return ""
    return str(
        metadata.get("human_note") or metadata.get("run_human_note") or ""
    ).strip()


def cv_run_human_note_by_run_id(controller: InfoPanelController, run_id: str) -> str:
    target_run_id = str(run_id or "").strip()
    if not target_run_id:
        return ""
    for element in controller._all_elements():
        for entry in list(getattr(element, "image_series", []) or []):
            if (
                isinstance(entry, ImageAnnotationEntry)
                and str(getattr(entry, "cv_run_id", "") or "").strip() == target_run_id
            ):
                note = controller._entry_cv_run_human_note(entry)
                if note:
                    return note
    return ""


def update_cv_run_human_note_by_run_id(
    controller: InfoPanelController, run_id: str, text: str
) -> bool:
    target_run_id = str(run_id or "").strip()
    element_ids = tuple(
        str(getattr(element, "id", "") or "")
        for element in controller._all_elements()
        if any(
            isinstance(entry, ImageAnnotationEntry)
            and str(getattr(entry, "cv_run_id", "") or "").strip() == target_run_id
            for entry in list(getattr(element, "image_series", []) or [])
        )
    )
    return bool(
        controller._run_canvas_element_mutation(
            element_ids,
            lambda: controller._update_cv_run_human_note_by_run_id_without_history(
                run_id,
                text,
            ),
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить заметку CV run"),
        )
    )


def update_cv_run_human_note_by_run_id_without_history(
    controller: InfoPanelController,
    run_id: str,
    text: str,
) -> bool:
    target_run_id = str(run_id or "").strip()
    if not target_run_id:
        return False
    changed = False
    found = False
    selected_element_id = controller.current_selected_element_id
    for element in controller._all_elements():
        target_entry = None
        for entry in list(getattr(element, "image_series", []) or []):
            if (
                isinstance(entry, ImageAnnotationEntry)
                and str(getattr(entry, "cv_run_id", "") or "").strip() == target_run_id
            ):
                target_entry = entry
                break
        if target_entry is None:
            continue
        found = True
        changed = (
            controller._update_cv_run_human_note(
                element,
                target_entry,
                str(text or "").strip(),
            )
            or changed
        )
        if selected_element_id == getattr(element, "id", None):
            controller._update_view_for_selected_element(element.id)
    if changed:
        canvas = getattr(controller.main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None) if canvas else None
        if data_manager and hasattr(data_manager, "trigger_auto_save"):
            data_manager.trigger_auto_save()
        history.mark_dirty_for_legacy_host(controller)
    return found


def update_cv_run_human_note(
    controller: InfoPanelController,
    element: ScreenElement,
    target_entry: ImageAnnotationEntry,
    text: str,
) -> bool:
    run_id = str(getattr(target_entry, "cv_run_id", "") or "").strip()
    entries = []
    for entry in list(getattr(element, "image_series", []) or []):
        if run_id and str(getattr(entry, "cv_run_id", "") or "").strip() == run_id:
            entries.append(entry)
    if not entries:
        entries = [target_entry]

    changed = False
    for entry in entries:
        metadata = getattr(entry, "cv_metadata", {}) or {}
        payload = dict(metadata) if isinstance(metadata, dict) else {}
        if str(payload.get("human_note") or "").strip() == text:
            continue
        payload["human_note"] = text
        payload.pop("run_human_note", None)
        entry.cv_metadata = payload
        changed = True
    return changed
