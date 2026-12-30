from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, QT_TRANSLATE_NOOP, Signal
from PySide6.QtGui import QPixmap

from screen_selector.cv.results.cv_saver import append_image_to_element_series
from screen_selector.capture.domain.frame_bound_image_series_index import FrameBoundImageSeriesIndexError
from screen_selector.selector.domain.image_capture_frame import is_image_capture_frame

logger = logging.getLogger(__name__)


@dataclass
class FrameBoundSeriesCaptureSession:
    area_id: str
    started_at: str
    captured_frame_indices: set[int] = field(default_factory=set)
    captured_count: int = 0
    geometry_revision: int = 0


class FrameBoundSeriesCaptureController(QObject):
    """Captures an image element from timeline frames into its image_series."""

    state_changed = Signal()
    capture_added = Signal(str, int, object)
    status_message = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, main_window, index_service=None, parent=None):
        qobject_parent = parent if isinstance(parent, QObject) else None
        if qobject_parent is None and isinstance(main_window, QObject):
            qobject_parent = main_window
        super().__init__(qobject_parent)
        self.main_window = main_window
        self.index_service = index_service
        self.session: FrameBoundSeriesCaptureSession | None = None
        self.active_area_id = ""

    def set_index_service(self, index_service) -> None:
        self.index_service = index_service
        self.state_changed.emit()

    def capture_project_state(self) -> dict[str, Any]:
        service = self.index_service
        if service is None:
            raise RuntimeError("Frame-bound index service is not initialized.")
        return dict(service.snapshot())

    def restore_project_state(self, payload: object) -> None:
        service = self.index_service
        if service is None:
            raise RuntimeError("Frame-bound index service is not initialized.")
        service.restore_snapshot(payload)
        self.state_changed.emit()

    def reset_project_state(self) -> bool:
        self.session = None
        self.active_area_id = ""
        service = self.index_service
        clear_index = getattr(service, "clear", None)
        revoke_binding = getattr(service, "revoke_project_binding", None)
        if not callable(clear_index) or not callable(revoke_binding):
            self._report_error(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сервис индекса захватов рамок не поддерживает полный сброс проекта.",
                )
            )
            return False
        try:
            revoke_binding()
            clear_index()
        except Exception as exc:
            logger.exception("Failed to reset frame-bound project state.")
            self._report_error(str(exc))
            self.state_changed.emit()
            return False
        self.state_changed.emit()
        return True

    def release_element(self, element_id: str, *, reason: str) -> bool:
        normalized = str(element_id or "").strip()
        if not normalized:
            self._report_error(QCoreApplication.translate(
                "SelectorMessages",
                "Не указан ID удаляемой рамки изображения.",
            ))
            return False
        remover = getattr(self.index_service, "remove_area", None)
        if not callable(remover):
            self._report_error(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сервис индекса захватов рамок не поддерживает удаление рамки.",
                )
            )
            return False
        try:
            removed = tuple(remover(normalized) or ())
        except Exception as exc:
            logger.exception(
                "Failed to release frame-bound element %s reason=%s.",
                normalized,
                reason,
            )
            self._report_error(str(exc))
            return False
        files_removed = True
        defer_file_cleanup = getattr(self.main_window, "project_undo_service", None) is not None
        for capture in removed:
            image_path = (
                capture.get("image_path", "")
                if isinstance(capture, dict)
                else getattr(capture, "image_path", "")
            )
            if image_path and not defer_file_cleanup and not self._remove_capture_file(str(image_path)):
                files_removed = False
        session_stopped = self.session is not None and self.session.area_id == normalized
        if session_stopped:
            self.session = None
        active_cleared = self.active_area_id == normalized
        if active_cleared:
            self.active_area_id = ""
        if removed or session_stopped or active_cleared:
            logger.info(
                "Frame-bound element released element=%s captures=%s reason=%s.",
                normalized,
                len(removed),
                reason,
            )
            self.state_changed.emit()
        return files_removed

    def release_image_series_entry(
        self,
        element_id: str,
        annotation_target_id: str,
    ) -> bool:
        remover = getattr(self.index_service, "remove_capture_for_entry", None)
        if not callable(remover):
            self._report_error(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Сервис индекса захватов рамок не поддерживает удаление записи.",
                )
            )
            return False
        try:
            removed = tuple(remover(element_id, annotation_target_id) or ())
        except Exception as exc:
            logger.exception(
                "Failed to release frame-bound image entry element=%s target=%s.",
                element_id,
                annotation_target_id,
            )
            self._report_error(str(exc))
            return False
        files_removed = True
        defer_file_cleanup = getattr(self.main_window, "project_undo_service", None) is not None
        for capture in removed:
            image_path = (
                capture.get("image_path", "")
                if isinstance(capture, dict)
                else getattr(capture, "image_path", "")
            )
            if image_path and not defer_file_cleanup and not self._remove_capture_file(str(image_path)):
                files_removed = False
        if self.session is not None and self.session.area_id == str(element_id):
            for capture in removed:
                frame_index = (
                    capture.get("frame_index")
                    if isinstance(capture, dict)
                    else getattr(capture, "frame_index", None)
                )
                if frame_index is not None:
                    normalized_frame_index = int(frame_index)
                    if normalized_frame_index in self.session.captured_frame_indices:
                        self.session.captured_frame_indices.discard(
                            normalized_frame_index
                        )
                        self.session.captured_count = max(
                            0,
                            self.session.captured_count - 1,
                        )
        if removed:
            self.state_changed.emit()
        return files_removed

    def set_active_area(self, area_id: str | None) -> None:
        normalized = str(area_id or "").strip()
        if normalized == self.active_area_id:
            return
        self.active_area_id = normalized
        self.state_changed.emit()

    def get_active_frame_bound_series_area_id(self) -> str:
        return self.active_area_id

    def get_frame_bound_series_captures(self, area_id: str) -> tuple[dict, ...]:
        return tuple(
            capture.to_dict() if hasattr(capture, "to_dict") else dict(capture)
            for capture in self.captures_for_area(area_id)
        )

    def count_frame_bound_series_captures_in_ranges(self, ranges: object) -> int:
        counter = getattr(self.index_service, "count_records_in_frame_ranges", None)
        return int(counter(ranges) if callable(counter) else 0)

    def remap_frame_bound_series_captures_after_delete(
        self,
        ranges: object,
    ) -> None:
        remapper = getattr(self.index_service, "remap_after_frame_delete", None)
        if not callable(remapper):
            raise RuntimeError(
                "Frame-bound image-series index does not support frame remap."
            )
        remapper(ranges)
        self.state_changed.emit()

    def remap_reordered_frames(self, segments) -> None:
        self.index_service.remap_reordered_frames(segments)
        self.state_changed.emit()

    def is_recording(self, area_id: str | None = None) -> bool:
        if self.session is None:
            return False
        return area_id is None or self.session.area_id == str(area_id)

    def captures_for_area(self, area_id: str) -> tuple[Any, ...]:
        service = self.index_service
        getter = getattr(service, "captures_for_area", None)
        if not callable(getter):
            return ()
        captures = getter(str(area_id))
        return tuple(captures or ())

    def can_capture(self, area_id: str) -> tuple[bool, str]:
        try:
            self._require_area(area_id)
            self._require_capture_widget()
            self._require_index_service()
        except RuntimeError as exc:
            return False, str(exc)
        except Exception as exc:
            logger.exception("Unexpected frame capture availability failure.")
            return False, str(exc)
        if self.session is not None and self.session.area_id != str(area_id):
            return False, QCoreApplication.translate(
                "SelectorMessages",
                "Сейчас записывается серия другой рамки.",
            )
        return True, ""

    def start(self, area_id: str) -> bool:
        area_id = str(area_id or "").strip()
        ok, reason = self.can_capture(area_id)
        if not ok:
            self._report_error(reason)
            return False
        if self.session is not None:
            if self.session.area_id == area_id:
                return True
            self._report_error(QCoreApplication.translate(
                "SelectorMessages",
                "Сейчас записывается серия другой рамки.",
            ))
            return False
        self.session = FrameBoundSeriesCaptureSession(
            area_id=area_id,
            started_at=_utc_now(),
            geometry_revision=int(
                getattr(self._require_area(area_id), "geometry_revision", 0)
            ),
        )
        self.set_active_area(area_id)
        self.status_message.emit(QCoreApplication.translate(
            "SelectorMessages",
            "Запись серии из рамки начата.",
        ))
        self.state_changed.emit()
        return True

    def handle_geometry_changed(
        self,
        area_id: str,
        *,
        geometry_revision: int,
    ) -> None:
        normalized = str(area_id or "").strip()
        if self.session is None or self.session.area_id != normalized:
            return
        if int(self.session.geometry_revision) == int(geometry_revision):
            return
        from screen_selector.capture.settings.frame_bound_settings_access import (
            FrameBoundGeometrySettings,
        )

        settings = FrameBoundGeometrySettings.load(
            getattr(self.main_window, "settings_manager", None)
        )
        should_restart = settings.geometry_change_policy == "restart"
        self.stop(normalized)
        if should_restart:
            if not self.start(normalized):
                self._report_error(
                    QCoreApplication.translate(
                        "FrameBoundSeriesCaptureController",
                        "Не удалось перезапустить запись серии после изменения рамки.",
                    )
                )
                return
            self.status_message.emit(
                QCoreApplication.translate(
                    "FrameBoundSeriesCaptureController",
                    "Геометрия рамки изменена: запись серии начата заново.",
                )
            )
        else:
            self.status_message.emit(
                QCoreApplication.translate(
                    "FrameBoundSeriesCaptureController",
                    "Геометрия рамки изменена: запись серии остановлена.",
                )
            )

    def stop(self, area_id: str | None = None) -> bool:
        if self.session is None:
            return False
        if area_id is not None and self.session.area_id != str(area_id):
            self._report_error(QCoreApplication.translate(
                "SelectorMessages",
                "Указанная рамка не является активной записью.",
            ))
            return False
        captured_count = self.session.captured_count
        self.session = None
        self.status_message.emit(
            QCoreApplication.translate(
                "SelectorMessages",
                "Запись серии из рамки остановлена. Захвачено кадров: {captured_count}.",
            ).format(captured_count=captured_count)
        )
        self.state_changed.emit()
        return True

    def capture_current(self, area_id: str) -> bool:
        try:
            widget = self._require_capture_widget()
            getter = getattr(widget, "get_current_frame_number", None)
            if not callable(getter):
                controller = getattr(widget, "controller", None)
                getter = getattr(controller, "get_current_frame_number", None)
            if not callable(getter):
                raise RuntimeError(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Capture widget не предоставляет номер текущего кадра.",
                    )
                )
            frame_index = int(getter())
        except Exception as exc:
            logger.exception("Failed to resolve current capture frame.")
            self._report_error(str(exc))
            return False
        return self.capture_frame(str(area_id), frame_index)

    def on_current_frame_changed(self, frame_index: int) -> None:
        if self.session is None:
            return
        try:
            self._require_area(self.session.area_id)
        except RuntimeError as exc:
            stopped_area_id = self.session.area_id
            self.session = None
            logger.error(
                "Frame-bound recording stopped because its target is invalid: "
                "area=%s error=%s",
                stopped_area_id,
                exc,
            )
            self._report_error(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Запись серии остановлена: {exc}",
                ).format(exc=exc)
            )
            self.state_changed.emit()
            return
        if int(frame_index) in self.session.captured_frame_indices:
            self.status_message.emit(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Кадр {value} уже захвачен в текущей сессии.",
                ).format(value=int(frame_index) + 1)
            )
            return
        self.capture_frame(self.session.area_id, int(frame_index))

    def capture_frame(self, area_id: str, frame_index: int) -> bool:
        area_id = str(area_id or "").strip()
        project_gateway = None
        project_history_boundary = None
        image_path = ""
        try:
            area = self._require_area(area_id)
            widget = self._require_capture_widget()
            index_service = self._require_index_service()
            frame_index = int(frame_index)
            if frame_index < 0:
                raise RuntimeError(QCoreApplication.translate(
                    "SelectorMessages",
                    "Индекс кадра не может быть отрицательным.",
                ))
            if self._has_capture(area_id, frame_index):
                self.status_message.emit(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Для рамки уже существует захват кадра {value}.",
                    ).format(value=frame_index + 1)
                )
                return False
            canvas_controller = getattr(self.main_window, "canvas_controller", None)
            if canvas_controller is not None:
                project_gateway = getattr(
                    canvas_controller,
                    "_project_mutation_gateway",
                    lambda: None,
                )()
                if project_gateway is not None:
                    project_history_boundary = project_gateway.begin_checkpoint()
            pixmap = self._frame(widget, frame_index)
            self._validate_geometry(area, pixmap)
            image_path = self._save_crop(area, pixmap, frame_index)
            entry = append_image_to_element_series(
                self.main_window,
                area,
                image_path,
                f"f{frame_index + 1}",
                "frame_bound_series_capture",
                select_element_id=area.id,
                set_primary_region_if_empty=False,
                record_project_history=False,
            )
            if entry is None or entry not in area.image_series:
                self._remove_capture_file(image_path)
                raise RuntimeError(QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось добавить crop в image_series рамки.",
                ))
            capture = self._capture_record(area, entry, image_path, frame_index)
            try:
                index_service.add_capture(area_id, capture)
            except Exception as exc:
                area.image_series.remove(entry)
                self._remove_capture_file(image_path)
                self._refresh_after_rollback(area.id)
                raise RuntimeError(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Не удалось записать привязку захвата в индекс; image_series entry "
                        "и PNG были удалены.",
                    )
                ) from exc
            if project_gateway is not None and project_history_boundary is not None:
                project_gateway.record_checkpoint_applied(
                    project_history_boundary,
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Добавить захват кадра в серию"),
                )
        except Exception as exc:
            if project_gateway is not None and project_history_boundary is not None:
                try:
                    project_gateway.rollback_checkpoint(project_history_boundary)
                except Exception:
                    logger.critical(
                        "frame_bound_series_capture.rollback_failed "
                        "area_id=%s frame_index=%s",
                        area_id,
                        frame_index,
                        exc_info=True,
                    )
            if image_path:
                self._remove_capture_file(image_path)
            logger.exception(
                "frame_bound_series_capture.failed area_id=%s frame_index=%s",
                area_id,
                frame_index,
            )
            self._report_error(str(exc))
            return False

        if self.session is not None and self.session.area_id == area_id:
            self.session.captured_frame_indices.add(frame_index)
            self.session.captured_count += 1
        self.capture_added.emit(area_id, frame_index, capture)
        self.status_message.emit(QCoreApplication.translate(
            "SelectorMessages",
            "Кадр {value} добавлен в серию рамки.",
        ).format(value=frame_index + 1))
        self.state_changed.emit()
        return True

    def _require_area(self, area_id: str):
        canvas = getattr(self.main_window, "canvas_controller", None)
        elements = getattr(canvas, "elements_cache", None)
        area = elements.get(str(area_id)) if isinstance(elements, dict) else None
        if area is None:
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Рамка '{area_id}' не найдена.",
            ).format(area_id=area_id))
        if not is_image_capture_frame(area):
            raise RuntimeError(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Selection area является geometry-only контейнером и не может "
                    "захватывать кадры. Выберите рамку изображения.",
                )
            )
        lock_checker = getattr(canvas, "is_object_locked", None)
        if not callable(lock_checker):
            raise RuntimeError(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "CanvasController не предоставляет проверку блокировки рамки.",
                )
            )
        if lock_checker("element", str(area.id)):
            raise RuntimeError(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Рамка изображения заблокирована. Разблокируйте её перед захватом.",
                )
            )
        return area

    def _require_capture_widget(self):
        widget = getattr(self.main_window, "screen_capture_widget", None)
        if widget is None:
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Capture widget недоступен.",
            ))
        count_getter = getattr(widget, "get_frame_count", None)
        if not callable(count_getter) or int(count_getter()) <= 0:
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "На таймлайне нет кадров для захвата.",
            ))
        return widget

    def _require_index_service(self):
        service = self.index_service
        if not callable(getattr(service, "add_capture", None)):
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Сервис индекса frame-bound image series недоступен.",
            ))
        if not callable(getattr(service, "captures_for_area", None)):
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Сервис индекса не предоставляет captures_for_area().",
            ))
        try:
            service.require_project_state_available()
        except FrameBoundImageSeriesIndexError as exc:
            raise RuntimeError(QCoreApplication.translate(
                "FrameBoundSeriesCaptureController",
                "Индекс захватов недоступен после смены проекта. Загрузите проект повторно.",
            )) from exc
        return service

    @staticmethod
    def _frame(widget, frame_index: int) -> QPixmap:
        count = int(widget.get_frame_count())
        if frame_index >= count:
            raise RuntimeError(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Кадр {frame_index} вне диапазона таймлайна из {count} кадров.",
                ).format(frame_index=frame_index + 1, count=count)
            )
        pixmap = widget.get_frame(frame_index)
        if not isinstance(pixmap, QPixmap) or pixmap.isNull():
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Кадр {value} недоступен.",
            ).format(value=frame_index + 1))
        return pixmap

    @staticmethod
    def _validate_geometry(area, pixmap: QPixmap) -> None:
        if area.width <= 0 or area.height <= 0:
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Рамка имеет некорректную геометрию.",
            ))
        if (
            area.x1 < 0
            or area.y1 < 0
            or area.x2 > pixmap.width()
            or area.y2 > pixmap.height()
        ):
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Рамка выходит за границы текущего кадра.",
            ))

    def _save_crop(self, area, pixmap: QPixmap, frame_index: int) -> str:
        manager = getattr(self.main_window, "screenshot_manager", None)
        capture = getattr(manager, "capture_element_view", None)
        if not callable(capture):
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Screenshot manager не поддерживает crop рамки.",
            ))
        image_path = capture(
            area,
            f"frame_bound_f{frame_index + 1:06d}",
            pixmap,
        )
        if not image_path:
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Не удалось сохранить crop текущего кадра.",
            ))
        return str(image_path)

    def _has_capture(self, area_id: str, frame_index: int) -> bool:
        for capture in self.captures_for_area(area_id):
            value = (
                capture.get("frame_index")
                if isinstance(capture, dict)
                else getattr(capture, "frame_index", None)
            )
            if value is not None and int(value) == int(frame_index):
                return True
        return False

    @staticmethod
    def _capture_record(area, entry, image_path: str, frame_index: int) -> dict:
        target_id = str(getattr(entry, "annotation_target_id", "") or "")
        return {
            "capture_id": f"cap_{area.id}_{frame_index:06d}_{target_id}",
            "frame_index": frame_index,
            "image_series_entry_id": target_id,
            "annotation_target_id": target_id,
            "annotation": str(getattr(entry, "annotation", "") or ""),
            "region_id": str(getattr(entry, "region_id", "") or ""),
            "image_path": image_path,
            "geometry_revision": int(getattr(area, "geometry_revision", 0)),
            "artifact_ref": str(getattr(entry, "artifact_ref", "") or ""),
            "bbox": [area.x1, area.y1, area.x2, area.y2],
            "captured_at": _utc_now(),
            "source": "capture_timeline",
        }

    def _refresh_after_rollback(self, area_id: str) -> None:
        info_panel = getattr(self.main_window, "info_panel_controller", None)
        refresh = getattr(info_panel, "refresh_element_tree", None)
        if callable(refresh):
            refresh(area_id)

    def _trusted_capture_roots(self) -> tuple[Path, ...]:
        roots: list[Path] = []
        screenshot_manager = getattr(self.main_window, "screenshot_manager", None)
        for value in (
            getattr(screenshot_manager, "session_data_path", ""),
            getattr(screenshot_manager, "directory", ""),
        ):
            if str(value or "").strip():
                roots.append(Path(value).resolve(strict=False))

        canvas = getattr(self.main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None)
        project_dir = str(getattr(data_manager, "current_project_dir", "") or "")
        if project_dir.strip():
            roots.append(Path(project_dir).resolve(strict=False))

        project_file = str(
            getattr(self.index_service, "_project_file_path", "") or ""
        ).strip()
        if project_file:
            roots.append(Path(project_file).resolve(strict=False).parent)

        return tuple(dict.fromkeys(roots))

    def _remove_capture_file(self, image_path: str) -> bool:
        path = Path(str(image_path or ""))
        resolved = path.resolve(strict=False)
        roots = self._trusted_capture_roots()
        if not roots or not any(resolved.is_relative_to(root) for root in roots):
            message = QCoreApplication.translate(
                "FrameBoundSeriesCaptureController",
                "Удаление файла захвата заблокировано: путь находится вне каталогов проекта.",
            )
            logger.error(
                "Blocked frame-bound file deletion outside trusted roots: path=%s roots=%s",
                resolved,
                [str(root) for root in roots],
            )
            self._report_error(message)
            return False
        try:
            if resolved.exists():
                if not resolved.is_file():
                    raise ValueError("capture path is not a regular file")
                resolved.unlink()
        except Exception as exc:
            logger.exception(
                "Failed to delete frame-bound capture file: %s",
                resolved,
            )
            self._report_error(
                QCoreApplication.translate(
                    "FrameBoundSeriesCaptureController",
                    "Не удалось удалить файл захвата: {error}",
                ).format(error=str(exc))
            )
            return False
        return True

    def _report_error(self, message: str) -> None:
        text = str(message or QCoreApplication.translate(
            "SelectorMessages",
            "Неизвестная ошибка захвата серии из рамки.",
        ))
        logger.error("frame_bound_series_capture.error: %s", message or "Unknown error capturing a frame series")
        self.error_occurred.emit(text)
        self.status_message.emit(text)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
