"""Series outputs.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

import os
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox

from screen_selector.cv.methods.core.output_modes import output_display_label
from screen_selector.cv.processing.image_processor import apply_output_mode_rgba
from screen_selector.selector.persistence.project_cv_store import (
    remove_output_from_cv_metadata,
    select_primary_output_in_cv_metadata,
)

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from . import history, series_capture


def on_delete_image_entry(controller: InfoPanelController, entry_ref):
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
                "InfoPanelController", "Запись для удаления не найдена."
            ),
        )
        return

    image_path = controller._entry_resolved_path(target_entry)

    reply = QMessageBox.question(
        controller.view,
        QCoreApplication.translate("InfoPanelController", "Подтверждение удаления"),
        QCoreApplication.translate(
            "InfoPanelController",
            "Вы уверены, что хотите удалить запись изображения для файла\n'{file_name}'?",
        ).format(file_name=os.path.basename(image_path)),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if reply == QMessageBox.StandardButton.Yes:
        capture_history = getattr(
            controller,
            "_capture_canvas_project_history_boundary",
            None,
        )
        if not callable(capture_history):
            capture_history = lambda: history.capture_canvas_project_history_boundary(
                controller
            )
        history_gateway, history_canvas, history_before = capture_history()
        entry_to_delete = target_entry
        if entry_to_delete:
            if not series_capture.release_frame_bound_image_entry(
                controller,
                element,
                entry_to_delete,
            ):
                notifications.warning(
                    controller.view,
                    QCoreApplication.translate(
                        "InfoPanelController", "Ошибка удаления"
                    ),
                    QCoreApplication.translate(
                        "InfoPanelController",
                        "Не удалось удалить привязку изображения к кадру. "
                        "Запись изображения сохранена; подробности в логе.",
                    ),
                )
                return
            element.image_series.remove(entry_to_delete)
            # Attempt to delete the image file if it is no longer used (optionally and carefully!)
            # if not any(e.image_path == image_path for e in self.selection_manager.get_all_elements_flat() for entry in e.image_series):
            #     try:
            #         os.remove(image_path)
            #         logger.info(f"Image file {image_path} deleted.")
            #     except OSError as e:
            #         logger.error(f"Error deleting file {image_path}: {e}")
            controller._update_view_for_selected_element(
                controller.current_selected_element_id
            )
            record_history = getattr(
                controller,
                "_record_canvas_project_history_boundary",
                history.record_canvas_project_history_boundary,
            )
            history_recorded = record_history(
                history_gateway,
                history_canvas,
                history_before,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить изображение из серии"),
            )
            if controller.main_window and not history_recorded:
                controller.main_window.mark_dirty()
            logger.info(
                f"Image record {image_path} deleted for element {element.id}."
            )
        else:
            notifications.warning(
                controller.view,
                QCoreApplication.translate("InfoPanelController", "Ошибка"),
                QCoreApplication.translate(
                    "InfoPanelController", "Запись для удаления не найдена."
                ),
            )


def on_delete_image_output(
    controller: InfoPanelController, run_id: str, output_kind: str
):
    if not controller.current_selected_element_id or not run_id or not output_kind:
        return
    element = controller.selection_manager.get_element_by_id(
        controller.current_selected_element_id
    )
    if not element:
        return

    reply = QMessageBox.question(
        controller.view,
        QCoreApplication.translate("InfoPanelController", "Подтверждение удаления"),
        QCoreApplication.translate(
            "InfoPanelController", "Убрать output '%1' из этой CV-записи?"
        ).replace("%1", output_display_label(output_kind)),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if reply != QMessageBox.StandardButton.Yes:
        return

    entry = controller._find_series_entry(element, {"cv_run_id": run_id})
    if entry is None:
        return

    metadata = getattr(entry, "cv_metadata", {}) or {}
    if not isinstance(metadata, dict):
        return

    history_gateway, history_canvas, history_before = (
        controller._capture_canvas_project_history_boundary()
    )

    metadata, mutation = remove_output_from_cv_metadata(metadata, output_kind)
    target_kind = str(output_kind or "").strip().lower()
    entry.cv_metadata = metadata

    remaining_tiles = controller._build_output_tiles_for_entry(entry)
    remaining_tiles = [
        tile
        for tile in remaining_tiles
        if str(tile.get("kind") or "").strip().lower() != target_kind
    ]

    for candidate_path in [str(mutation.get("removed_path") or "").strip()]:
        # Preserve bytes while project history is active.  Metadata undo
        # is only valid if the removed artifact can be referenced again.
        if history_gateway is not None or Path(candidate_path).parent.name == "image_objects":
            continue
        if candidate_path and os.path.exists(candidate_path):
            try:
                os.remove(candidate_path)
            except OSError:
                logger.debug("Failed to delete the output file: %s", candidate_path)

    if not remaining_tiles:
        if not series_capture.release_frame_bound_image_entry(
            controller,
            element,
            entry,
        ):
            logger.error(
                "InfoPanelController: CV output removed but image entry "
                "was retained because frame-bound cleanup failed: "
                "element=%s run=%s output=%s.",
                element.id,
                run_id,
                output_kind,
            )
            notifications.warning(
                controller.view,
                QCoreApplication.translate("InfoPanelController", "Ошибка удаления"),
                QCoreApplication.translate(
                    "InfoPanelController",
                    "Output удалён, но запись изображения сохранена: "
                    "не удалось очистить её привязку к кадру.",
                ),
            )
            controller._record_canvas_project_history_boundary(
                history_gateway,
                history_canvas,
                history_before,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить output CV"),
            )
            return
        try:
            element.image_series.remove(entry)
        except ValueError:
            pass
    else:
        primary_tile = next(
            (tile for tile in remaining_tiles if bool(tile.get("is_primary"))),
            None,
        )
        if primary_tile is None:
            primary_tile = remaining_tiles[0]
        metadata, _selection = select_primary_output_in_cv_metadata(
            metadata,
            str(primary_tile.get("kind") or ""),
        )
        entry.cv_metadata = metadata
        entry.image_path = str(primary_tile.get("image_path") or entry.image_path)
        entry.output_kind = str(primary_tile.get("kind") or entry.output_kind)
        entry.artifact_ref = str(primary_tile.get("artifact_ref") or entry.artifact_ref)

    controller._update_view_for_selected_element(controller.current_selected_element_id)
    history_recorded = controller._record_canvas_project_history_boundary(
        history_gateway,
        history_canvas,
        history_before,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить output CV"),
    )
    if controller.main_window and not history_recorded:
        controller.main_window.mark_dirty()


def on_open_image_file(controller: InfoPanelController, image_path: str):
    if os.path.exists(image_path):
        from screen_selector.cv.image_artifacts.external_preview import external_image_path

        try:
            view_path = external_image_path(image_path)
        except (ValueError, OSError) as exc:
            logger.error("Could not materialize image preview: %s", exc)
            notifications.warning(controller.view, QCoreApplication.translate("InfoPanelController", "Ошибка"), str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(view_path)))
    else:
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Файл не найден"),
            QCoreApplication.translate(
                "InfoPanelController", "Файл изображения не найден: {image_path}"
            ).format(image_path=image_path),
        )


def on_change_image_output_mode(controller: InfoPanelController, entry_ref, mode: str):
    target_entry = None
    element = None
    if controller.current_selected_element_id:
        try:
            element = controller.selection_manager.get_element_by_id(
                controller.current_selected_element_id
            )
        except Exception:
            element = None
    if element is not None:
        target_entry = controller._find_series_entry(element, entry_ref)
        desired_output_kind = {
            "binary": "mask",
            "grayscale": "grayscale",
            "cutout": "cutout",
        }.get(str(mode or "").strip().lower(), "")
        if target_entry is not None and desired_output_kind:
            metadata = getattr(target_entry, "cv_metadata", {}) or {}
            metadata, selection = select_primary_output_in_cv_metadata(
                metadata,
                desired_output_kind,
            )
            output_path = str(selection.get("primary_output_path") or "").strip()
            output_ref = str(selection.get("primary_output_artifact_ref") or "").strip()
            if output_path and os.path.exists(output_path):
                history_gateway, history_canvas, history_before = (
                    controller._capture_canvas_project_history_boundary()
                )
                try:
                    target_entry.image_path = output_path
                except Exception:
                    pass
                try:
                    target_entry.output_kind = desired_output_kind
                except Exception:
                    pass
                try:
                    target_entry.artifact_ref = output_ref
                except Exception:
                    pass
                try:
                    target_entry.cv_metadata = metadata
                except Exception:
                    pass
                try:
                    controller._update_view_for_selected_element(
                        controller.current_selected_element_id
                    )
                except Exception:
                    pass
                history_recorded = controller._record_canvas_project_history_boundary(
                    history_gateway,
                    history_canvas,
                    history_before,
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Выбрать output CV"),
                )
                if controller.main_window and not history_recorded:
                    controller.main_window.mark_dirty()
                logger.info(
                    "InfoPanelController: output artifact switched without rewrite: path=%s, mode=%s",
                    output_path,
                    mode,
                )
                return
    image_path = ""
    if isinstance(entry_ref, dict):
        image_path = str(entry_ref.get("image_path") or "").strip()
    else:
        image_path = str(entry_ref or "").strip()
    if not image_path or not os.path.exists(image_path):
        return
    if Path(image_path).parent.name == "image_objects":
        from screen_selector.cv.results.output_derivatives import derive_output_mode

        try:
            if target_entry is None:
                raise ValueError("Image-series entry is unavailable")
            updated_metadata, asset = derive_output_mode(
                dict(target_entry.cv_metadata or {}), image_path, mode,
            )
            gateway, canvas, before = controller._capture_canvas_project_history_boundary()
            target_entry.cv_metadata = updated_metadata
            target_entry.assets = list(updated_metadata["assets"])
            target_entry.image_path = asset["path"]
            target_entry.artifact_ref = asset["artifact_ref"]
            target_entry.output_kind = asset["kind"]
            controller._update_view_for_selected_element(controller.current_selected_element_id)
            recorded = controller._record_canvas_project_history_boundary(gateway, canvas, before, label=QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Изменить формат изображения",
            ))
            if controller.main_window and not recorded:
                controller.main_window.mark_dirty()
        except (ValueError, OSError, KeyError) as exc:
            logger.exception("Could not derive immutable image output")
            notifications.warning(controller.view, QCoreApplication.translate("InfoPanelController", "Ошибка изменения формата"), str(exc))
        return
    logger.info(
        "InfoPanelController: request to change the series image format: path=%s, mode=%s",
        image_path,
        mode,
    )
    try:
        import cv2
        import numpy as np
    except Exception as e:
        logger.warning(
            f"Cannot change the image format: cv2/np is missing: {e}"
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Ошибка изменения формата"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Невозможно изменить формат изображения: модули обработки изображений недоступны.",
            ),
        )
        return
    try:
        artifact_before = Path(image_path).read_bytes()
    except OSError as exc:
        logger.error(
            "Failed to capture artifact before output-mode rewrite: %s",
            exc,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Ошибка изменения формата"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Не удалось подготовить файл для обратимого изменения.",
            ),
        )
        return
    rgba = None
    img = cv2.imread(image_path, cv2.IMREAD_UNCHANGED)
    if img is None:
        logger.warning(
            f"Failed to load the image for the format change: {image_path}"
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Ошибка изменения формата"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Не удалось загрузить изображение для изменения формата.",
            ),
        )
        return
    if img.ndim == 2:
        h, w = img.shape[:2]
        gray = img
        alpha = np.full((h, w), 255, dtype=gray.dtype)
        rgba = cv2.merge([gray, gray, gray, alpha])
    elif img.ndim == 3 and img.shape[2] == 3:
        h, w = img.shape[:2]
        b, g, r = cv2.split(img)
        alpha = np.full((h, w), 255, dtype=b.dtype)
        rgba = cv2.merge([r, g, b, alpha])
    elif img.ndim == 3 and img.shape[2] == 4:
        b, g, r, a = cv2.split(img)
        rgba = cv2.merge([r, g, b, a])
    else:
        logger.warning(
            f"Unknown image format for the format change: {image_path} shape={img.shape}"
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Ошибка изменения формата"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Неизвестный формат изображения для изменения формата.",
            ),
        )
        return
    rgba_converted = apply_output_mode_rgba(rgba, mode)
    if rgba_converted is None:
        rgba_converted = rgba
    save_img = cv2.cvtColor(rgba_converted, cv2.COLOR_RGBA2BGRA)
    try:
        if not cv2.imwrite(image_path, save_img):
            raise OSError("cv2.imwrite returned False")
    except Exception as e:
        logger.error(f"Failed to save the modified image {image_path}: {e}")
        notifications.critical(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Ошибка сохранения"),
            QCoreApplication.translate(
                "InfoPanelController", "Не удалось сохранить изменённое изображение."
            ),
        )
        return
    artifact_after = Path(image_path).read_bytes()
    artifact_history_recorded = False
    project_history = getattr(
        controller.main_window,
        "project_undo_service",
        None,
    )
    if project_history is not None:
        try:
            from screen_selector.selector.application.undo import (
                record_applied_file_replace,
            )

            history_result = record_applied_file_replace(
                project_history,
                image_path,
                before=artifact_before,
                after=artifact_after,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить формат артефакта изображения"),
            )
            if history_result is not None and not history_result.ok:
                Path(image_path).write_bytes(artifact_before)
                raise RuntimeError(
                    history_result.message or "artifact history rejected command"
                )
            artifact_history_recorded = bool(
                history_result is not None and history_result.ok
            )
        except Exception:
            logger.exception("Failed to record output-mode rewrite in project history")
            try:
                Path(image_path).write_bytes(artifact_before)
            except OSError:
                pass
            notifications.critical(
                controller.view,
                QCoreApplication.translate("InfoPanelController", "Ошибка сохранения"),
                QCoreApplication.translate(
                    "InfoPanelController",
                    "Изменение отменено: не удалось добавить его в историю проекта.",
                ),
            )
            return
    if (
        controller.main_window
        and artifact_after != artifact_before
        and not artifact_history_recorded
    ):
        controller.main_window.mark_dirty()
    try:
        controller._update_view_for_selected_element(
            controller.current_selected_element_id
        )
    except Exception:
        pass
    try:
        logger.info(
            "InfoPanelController: series image format updated successfully: path=%s, mode=%s",
            image_path,
            mode,
        )
    except Exception:
        pass
