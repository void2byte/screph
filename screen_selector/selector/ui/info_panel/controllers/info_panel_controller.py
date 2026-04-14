"""
Модуль для контроллера панели информации.
"""

from PySide6.QtCore import QObject, Signal, QUrl, Qt, QTimer
from PySide6.QtWidgets import (
    QInputDialog,
    QMessageBox,
    QDialog,
    QVBoxLayout,
    QLabel,
    QTextEdit,
    QDialogButtonBox,
)
from PySide6.QtGui import QDesktopServices  # Добавлен импорт QDesktopServices
import os
from datetime import datetime
from voice_control.voice_annotation_widget import (
    VoiceAnnotationWidget,
)  # Импорт VA виджета
from typing import Optional, List  # Добавлена List

from ..views import MainInfoPanelView
from screen_selector.selector.domain.models import ScreenElement, ImageAnnotationEntry
from screen_selector.cv.methods.core.output_modes import output_display_label
from screen_selector.cv.processing.image_processor import (
    apply_output_mode_rgba,
)
from screen_selector.selector.ui.info_panel.series_cards import (
    build_image_series_cards,
    build_output_tiles_for_entry,
)
from screen_selector.selector.persistence.project_cv_store import (
    remove_output_from_cv_metadata,
    select_primary_output_in_cv_metadata,
)

# from ....core.selection_manager import SelectionManager # SelectionManager передается в конструктор

# Логгер, если еще не определен
import logging

logger = logging.getLogger(__name__)


class InfoPanelController(QObject):
    # Сигнал, который будет переизлучаться для MainWindow
    element_selected_in_panel = Signal(object)  # element_id (str) или None

    def __init__(self, main_window, selection_manager, parent=None):
        super().__init__(parent)
        self.main_window = main_window  # Для доступа к ScreenshotManager и mark_dirty
        self.selection_manager = selection_manager
        self.current_selected_element_id: Optional[str] = (
            None  # Изменено на Optional[str]
        )

        # Инициализация представления
        self.view = MainInfoPanelView(
            controller=self, parent=main_window
        )  # Передаем controller и main_window как родителя
        self._connect_view_signals()

    def get_view_widget(self) -> MainInfoPanelView:
        return self.view

    def _connect_view_signals(self):
        self.view.tree_element_selected.connect(self.on_element_selected_from_tree)
        self.view.main_annotation_text_changed.connect(self.on_main_annotation_changed)
        self.view.add_current_view_to_series_requested.connect(
            self.on_add_current_view_to_series
        )
        self.view.edit_image_annotation_requested.connect(self.on_edit_image_annotation)
        self.view.delete_image_entry_requested.connect(self.on_delete_image_entry)
        self.view.delete_image_output_requested.connect(self.on_delete_image_output)
        self.view.open_image_file_requested.connect(self.on_open_image_file)
        self.view.change_image_output_mode_requested.connect(
            self.on_change_image_output_mode
        )

    # --- Обработчики сигналов от MainInfoPanelView ---
    def on_element_selected_from_tree(
        self, element_id: Optional[str]
    ):  # element_id теперь Optional[str]
        if not element_id:
            self.current_selected_element_id = None
            self.view.clear_details_panel()
            self.element_selected_in_panel.emit(
                None
            )  # Уведомляем MainWindow об отмене выбора
            return

        self.current_selected_element_id = element_id
        self.element_selected_in_panel.emit(element_id)  # Переизлучаем для MainWindow
        self._update_view_for_selected_element(
            element_id
        )  # Обновляем детали для выбранного элемента

    def on_main_annotation_changed(self, new_text: str):
        if self.current_selected_element_id:
            element = self.selection_manager.get_element_by_id(
                self.current_selected_element_id
            )
            if element and element.description_human != new_text:
                element.description_human = new_text
                # logger.debug(f"Главная аннотация для {element.id} обновлена: '{new_text[:30]}...'")
                if self.main_window:
                    self.main_window.mark_dirty()

    def on_add_current_view_to_series(self):
        if (
            not self.current_selected_element_id
            or not self.main_window
            or not self.main_window.screenshot_manager
        ):
            logger.warning(
                "Невозможно добавить вид: нет выбранного элемента, main_window или screenshot_manager."
            )
            QMessageBox.warning(
                self.view,
                self.tr("Ошибка"),
                self.tr("Не выбран элемент или отсутствует сервис скриншотов."),
            )
            return

        element = self.selection_manager.get_element_by_id(
            self.current_selected_element_id
        )
        if not element:
            logger.warning(
                f"Невозможно добавить вид: элемент {self.current_selected_element_id} не найден."
            )
            QMessageBox.warning(
                self.view,
                self.tr("Ошибка"),
                self.tr(f"Элемент {self.current_selected_element_id} не найден."),
            )
            return

        try:
            # Захват изображения элемента
            current_canvas_pixmap = self.main_window.canvas_controller.view.base_pixmap
            if not current_canvas_pixmap or current_canvas_pixmap.isNull():
                logger.warning(
                    "Не удалось получить изображение с холста для создания вида элемента."
                )
                QMessageBox.warning(
                    self.view,
                    self.tr("Ошибка"),
                    self.tr("Не удалось получить изображение с холста."),
                )
                # В качестве запасного варианта, можно сделать новый снимок, если это приемлемо
                # cropped_image_path = self.main_window.screenshot_manager.capture_element_view(element, source_pixmap=None)
                return  # или обработать ошибку иначе

            cropped_image_path = (
                self.main_window.screenshot_manager.capture_element_view(
                    element,
                    filename_prefix="series_view",
                    source_pixmap=current_canvas_pixmap,
                )
            )
            if cropped_image_path:
                existing_annotations = {
                    entry.annotation
                    for entry in element.image_series
                    if entry.annotation.isdigit()
                }
                next_annotation_num = 1
                while str(next_annotation_num) in existing_annotations:
                    next_annotation_num += 1
                annotation_text = str(next_annotation_num)

                from screen_selector.cv.results.cv_saver import (
                    append_image_to_element_series,
                )

                append_image_to_element_series(
                    self.main_window,
                    element,
                    cropped_image_path,
                    annotation_text,
                    "element_series_view",
                    select_element_id=self.current_selected_element_id,
                )
                element.image_series.sort(
                    key=lambda e: (
                        e.annotation.isdigit(),
                        int(e.annotation) if e.annotation.isdigit() else float("inf"),
                        e.annotation,
                    )
                )
                self._update_view_for_selected_element(self.current_selected_element_id)
                logger.info(
                    f"Новый вид с аннотацией '{annotation_text}' добавлен для элемента {element.id}."
                )
            else:
                QMessageBox.warning(
                    self.view,
                    self.tr("Ошибка захвата"),
                    self.tr("Не удалось захватить изображение элемента."),
                )
                logger.warning(
                    f"Не удалось захватить изображение для элемента {element.id}."
                )
        except Exception as e:
            logger.error(
                f"Ошибка при добавлении вида для элемента {element.id}: {e}",
                exc_info=True,
            )
            QMessageBox.critical(
                self.view,
                self.tr("Критическая ошибка"),
                self.tr(f"Произошла ошибка: {e}"),
            )

    def _entry_resolved_path(self, entry: ImageAnnotationEntry) -> str:
        raw_path = getattr(entry, "image_path", "") or ""
        return self._resolve_image_series_path(raw_path)

    def _find_series_entry(
        self,
        element: ScreenElement,
        entry_ref,
    ) -> Optional[ImageAnnotationEntry]:
        if element is None:
            return None
        ref_payload = entry_ref if isinstance(entry_ref, dict) else {}
        target_run_id = str(ref_payload.get("cv_run_id") or "").strip()
        target_path = str(ref_payload.get("image_path") or entry_ref or "").strip()

        for entry in getattr(element, "image_series", []) or []:
            entry_run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
            entry_path = str(getattr(entry, "image_path", "") or "").strip()
            resolved_path = self._resolve_image_series_path(entry_path)
            if target_run_id and entry_run_id == target_run_id:
                return entry
            if target_path and (entry_path == target_path or resolved_path == target_path):
                return entry
        return None

    def _build_output_tiles_for_entry(
        self,
        entry: ImageAnnotationEntry,
    ) -> list[dict]:
        return build_output_tiles_for_entry(entry, self._resolve_image_series_path)

    def _build_image_series_cards(self, element: ScreenElement) -> list[dict]:
        return build_image_series_cards(
            list(getattr(element, "image_series", []) or []),
            self._resolve_image_series_path,
        )

    def on_edit_image_annotation(self, entry_ref):
        """Открывает диалог редактирования аннотации для изображения с поддержкой VA."""
        if not self.current_selected_element_id:
            return

        element = self.selection_manager.get_element_by_id(
            self.current_selected_element_id
        )
        if not element:
            return

        target_entry = self._find_series_entry(element, entry_ref)

        if not target_entry:
            QMessageBox.warning(
                self.view,
                self.tr("Ошибка"),
                self.tr("Запись для редактирования не найдена."),
            )
            return

        # Создаем кастомный диалог с VA
        dialog = QDialog(self.view)
        dialog.setWindowTitle(self.tr("Аннотация к изображению"))
        dialog.setMinimumSize(400, 300)

        layout = QVBoxLayout(dialog)

        layout.addWidget(QLabel(self.tr("Введите аннотацию:")))

        text_edit = QTextEdit()
        text_edit.setPlainText(target_entry.annotation)
        layout.addWidget(text_edit)

        # Добавляем виджет голосовой аннотации
        voice_widget = VoiceAnnotationWidget(parent=dialog)
        layout.addWidget(voice_widget)

        # Обработчик завершения распознавания
        def on_annotation_ready(text):
            if text:
                # Добавляем текст к существующему или заменяем
                current_content = text_edit.toPlainText()
                if current_content:
                    text_edit.setPlainText(current_content + " " + text)
                else:
                    text_edit.setPlainText(text)

        voice_widget.annotation_ready.connect(on_annotation_ready)

        # Кнопки OK/Cancel
        button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        button_box.accepted.connect(dialog.accept)
        button_box.rejected.connect(dialog.reject)
        layout.addWidget(button_box)

        if dialog.exec() == QDialog.Accepted:
            new_text = text_edit.toPlainText()
            if target_entry.annotation != new_text:
                target_entry.annotation = new_text.strip()
                # Сортировка
                element.image_series.sort(
                    key=lambda e: (
                        e.annotation.isdigit(),
                        int(e.annotation) if e.annotation.isdigit() else float("inf"),
                        e.annotation,
                    )
                )
                # Обновляем UI
                self._update_view_for_selected_element(element.id)
                if self.main_window:
                    self.main_window.mark_dirty()
                logger.info(f"Аннотация изображения обновлена: {new_text[:30]}...")

    def on_delete_image_entry(self, entry_ref):
        if not self.current_selected_element_id:
            return
        element = self.selection_manager.get_element_by_id(
            self.current_selected_element_id
        )
        if not element:
            return

        target_entry = self._find_series_entry(element, entry_ref)
        if not target_entry:
            QMessageBox.warning(
                self.view,
                self.tr("Ошибка"),
                self.tr("Запись для удаления не найдена."),
            )
            return

        image_path = self._entry_resolved_path(target_entry)

        reply = QMessageBox.question(
            self.view,
            self.tr("Подтверждение удаления"),
            f"Вы уверены, что хотите удалить запись изображения для файла\n'{os.path.basename(image_path)}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            entry_to_delete = target_entry
            if entry_to_delete:
                element.image_series.remove(entry_to_delete)
                # Попытка удалить файл изображения, если он больше не используется (опционально и осторожно!)
                # if not any(e.image_path == image_path for e in self.selection_manager.get_all_elements_flat() for entry in e.image_series):
                #     try:
                #         os.remove(image_path)
                #         logger.info(f"Файл изображения {image_path} удален.")
                #     except OSError as e:
                #         logger.error(f"Ошибка удаления файла {image_path}: {e}")
                self._update_view_for_selected_element(self.current_selected_element_id)
                if self.main_window:
                    self.main_window.mark_dirty()
                logger.info(
                    f"Запись изображения {image_path} удалена для элемента {element.id}."
                )
            else:
                QMessageBox.warning(
                    self.view,
                    self.tr("Ошибка"),
                    self.tr("Запись для удаления не найдена."),
                )

    def on_delete_image_output(self, run_id: str, output_kind: str):
        if not self.current_selected_element_id or not run_id or not output_kind:
            return
        element = self.selection_manager.get_element_by_id(
            self.current_selected_element_id
        )
        if not element:
            return

        reply = QMessageBox.question(
            self.view,
            self.tr("Подтверждение удаления"),
            self.tr("Убрать output '%1' из этой CV-записи?")
            .replace("%1", output_display_label(output_kind)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        entry = self._find_series_entry(element, {"cv_run_id": run_id})
        if entry is None:
            return

        metadata = getattr(entry, "cv_metadata", {}) or {}
        if not isinstance(metadata, dict):
            return

        metadata, mutation = remove_output_from_cv_metadata(metadata, output_kind)
        target_kind = str(output_kind or "").strip().lower()
        entry.cv_metadata = metadata

        remaining_tiles = self._build_output_tiles_for_entry(entry)
        remaining_tiles = [
            tile
            for tile in remaining_tiles
            if str(tile.get("kind") or "").strip().lower() != target_kind
        ]

        for candidate_path in [str(mutation.get("removed_path") or "").strip()]:
            if candidate_path and os.path.exists(candidate_path):
                try:
                    os.remove(candidate_path)
                except OSError:
                    logger.debug("Не удалось удалить output-файл: %s", candidate_path)

        if not remaining_tiles:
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

        self._update_view_for_selected_element(self.current_selected_element_id)
        if self.main_window:
            self.main_window.mark_dirty()

    def on_open_image_file(self, image_path: str):
        if os.path.exists(image_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(image_path))
        else:
            QMessageBox.warning(
                self.view,
                self.tr("Файл не найден"),
                self.tr(f"Файл изображения не найден: {image_path}"),
            )

    def on_change_image_output_mode(self, entry_ref, mode: str):
        target_entry = None
        element = None
        if self.current_selected_element_id:
            try:
                element = self.selection_manager.get_element_by_id(
                    self.current_selected_element_id
                )
            except Exception:
                element = None
        if element is not None:
            target_entry = self._find_series_entry(element, entry_ref)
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
                output_ref = str(
                    selection.get("primary_output_artifact_ref") or ""
                ).strip()
                if output_path and os.path.exists(output_path):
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
                        self._update_view_for_selected_element(
                            self.current_selected_element_id
                        )
                    except Exception:
                        pass
                    if self.main_window:
                        self.main_window.mark_dirty()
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
        logger.info(
            "InfoPanelController: запрос смены формата изображения серии: path=%s, mode=%s",
            image_path,
            mode,
        )
        try:
            import cv2
            import numpy as np
        except Exception as e:
            logger.warning(
                f"Невозможно изменить формат изображения: отсутствует cv2/np: {e}"
            )
            QMessageBox.warning(
                self.view,
                self.tr("Ошибка изменения формата"),
                self.tr(
                    "Невозможно изменить формат изображения: модули обработки изображений недоступны."
                ),
            )
            return
        rgba = None
        img = cv2.imread(image_path, cv2.IMREAD_UNCHANGED)
        if img is None:
            logger.warning(
                f"Не удалось загрузить изображение для изменения формата: {image_path}"
            )
            QMessageBox.warning(
                self.view,
                self.tr("Ошибка изменения формата"),
                self.tr("Не удалось загрузить изображение для изменения формата."),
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
                f"Неизвестный формат изображения для изменения формата: {image_path} shape={img.shape}"
            )
            QMessageBox.warning(
                self.view,
                self.tr("Ошибка изменения формата"),
                self.tr("Неизвестный формат изображения для изменения формата."),
            )
            return
        rgba_converted = apply_output_mode_rgba(rgba, mode)
        if rgba_converted is None:
            rgba_converted = rgba
        save_img = cv2.cvtColor(rgba_converted, cv2.COLOR_RGBA2BGRA)
        try:
            cv2.imwrite(image_path, save_img)
        except Exception as e:
            logger.error(
                f"Не удалось сохранить изменённое изображение {image_path}: {e}"
            )
            QMessageBox.critical(
                self.view,
                self.tr("Ошибка сохранения"),
                self.tr("Не удалось сохранить изменённое изображение."),
            )
            return
        try:
            self._update_view_for_selected_element(self.current_selected_element_id)
        except Exception:
            pass
        try:
            logger.info(
                "InfoPanelController: формат изображения серии успешно обновлён: path=%s, mode=%s",
                image_path,
                mode,
            )
        except Exception:
            pass

    # --- Методы для обновления представлений извне (вызываются MainWindow или самим контроллером) ---
    def update_for_new_selection(
        self, element_id: Optional[str]
    ):  # element_id уже Optional[str]
        """Вызывается, когда элемент выбирается извне панели (например, на холсте)."""
        self.current_selected_element_id = element_id
        # Вызываем select_item_in_tree у ElementTreeWidget через MainInfoPanelView
        # emit_signal=False здесь не нужно, т.к. select_element_in_tree_display не имеет такого параметра,
        # а сам ElementTreeWidget.select_item_in_tree по умолчанию emit_signal=True.
        # Это нормально, так как этот метод вызывается при ВНЕШНЕМ выборе (на холсте),
        # и InfoPanelController должен отреагировать на это выделение, в том числе и обновить свои представления.
        # Сигнал от дерева пойдет обратно в on_element_selected_from_tree, который затем вызовет _update_view_for_selected_element.
        # Чтобы избежать двойного обновления _update_view_for_selected_element (один раз здесь, другой раз из on_element_selected_from_tree),
        # мы можем положиться на то, что on_element_selected_from_tree будет вызван после select_element_in_tree_display и сделает нужные обновления.
        # Однако, если select_element_in_tree_display не вызывает сигнал (например, если элемент уже выбран),
        # то _update_view_for_selected_element здесь необходим.
        # Текущая реализация ElementTreeWidget.select_item_in_tree отправляет сигнал, если emit_signal=True (по умолчанию True).
        # Если элемент уже выбран, setCurrentItem не вызовет itemClicked, но мы все равно хотим обновить детали.

        self.view.select_element_in_tree_display(
            element_id
        )  # Это выделит элемент в дереве
        self._update_view_for_selected_element(
            element_id
        )  # И обновит остальные детали панели

    def _update_view_for_selected_element(self, element_id: Optional[str]):
        """Обновляет панель деталей (свойства, серия изображений) для указанного элемента."""
        self.current_selected_element_id = element_id  # Обновляем состояние контроллера

        logger.debug(
            f"_update_view_for_selected_element: ID элемента = {self.current_selected_element_id}"
        )
        if not self.current_selected_element_id:
            logger.debug(
                "_update_view_for_selected_element: No element selected, calling clear_details_panel."
            )
            self.view.clear_details_panel()
            return

        element = self.selection_manager.get_element_by_id(
            self.current_selected_element_id
        )
        if element:
            # Получаем данные OmniParser из properties
            ui_label = element.properties.get("ui_label", "")
            ui_class = element.properties.get("ui_class", "")
            ui_info = ui_label
            if ui_class:
                ui_info = f"{ui_label} [{ui_class}]" if ui_label else f"[{ui_class}]"
            
            # Обновляем данные: главная аннотация, OCR текст и UI Label
            self.view.element_properties.set_element_data(
                element.description_human or "", element.ocr_text or "", ui_info
            )
            # Показывать OCR поле только если есть OCR текст
            self.view.element_properties.show_ocr_field(bool(element.ocr_text))
            # Показывать UI Label поле только если есть данные OmniParser
            self.view.element_properties.show_ui_label_field(bool(ui_label or ui_class))
            # self.view.update_properties_display(element.properties) # TODO: Реализовать, если нужно детализированное отображение
            image_series_data = self._build_image_series_cards(element)
            self.view.update_image_series_display(image_series_data)
            logger.debug(
                f"_update_view_for_selected_element: Element {element.id} found, calling show_details_panel."
            )
            self.view.show_details_panel()
        else:
            logger.debug(
                f"_update_view_for_selected_element: Element {self.current_selected_element_id} NOT found, calling clear_details_panel."
            )
            self.view.clear_details_panel()
            logger.warning(
                f"_update_view_for_selected_element: Элемент {self.current_selected_element_id} не найден."
            )

    def update_tree_display(self):
        elements_data = self.selection_manager.get_all_elements_for_tree_view()
        self.view.update_element_tree_display(
            elements_data, self.current_selected_element_id
        )

    def _resolve_image_series_path(self, image_path: str) -> str:
        if not image_path:
            return image_path
        try:
            norm = os.path.normpath(image_path)
        except Exception:
            norm = image_path
        if os.path.isabs(norm) and os.path.exists(norm):
            return norm

        project_path = getattr(
            getattr(self.main_window, "canvas_controller", None),
            "current_project_file_path",
            None,
        )
        project_dir = None
        if project_path and os.path.exists(project_path):
            project_dir = os.path.dirname(project_path)

        rel_candidate = None
        if project_dir and not os.path.isabs(norm):
            rel_candidate = os.path.normpath(os.path.join(project_dir, norm))
            if os.path.exists(rel_candidate):
                return rel_candidate

        session_dir = getattr(
            getattr(self.main_window, "screenshot_manager", None),
            "session_data_path",
            None,
        )
        session_candidate = None
        if session_dir and not os.path.isabs(norm):
            session_candidate = os.path.normpath(os.path.join(session_dir, norm))
            if os.path.exists(session_candidate):
                return session_candidate
        if session_dir:
            candidate = os.path.normpath(os.path.join(session_dir, os.path.basename(norm)))
            if os.path.exists(candidate):
                return candidate

        return rel_candidate or session_candidate or norm

    def add_initial_view_for_element_if_needed(self, element_id: str):
        if not element_id:
            logger.debug(
                "add_initial_view_for_element_if_needed: Попытка добавить начальный вид для None ID."
            )
            return

        element = self.selection_manager.get_element_by_id(element_id)
        if not element:
            logger.warning(
                f"add_initial_view_for_element_if_needed: Элемент с ID {element_id} не найден."
            )
            return

        # Проверяем, есть ли уже "нулевой" вид (или любой другой числовой вид)
        has_initial_view = any(
            entry.annotation == "0" or entry.annotation.isdigit()
            for entry in element.image_series
        )

        if not has_initial_view:
            logger.debug(
                f"Попытка добавить начальный вид '0' для элемента {element_id}"
            )
            # Захват изображения элемента
            current_canvas_pixmap = self.main_window.canvas_controller.view.base_pixmap
            if not current_canvas_pixmap or current_canvas_pixmap.isNull():
                logger.warning(
                    "Не удалось получить изображение с холста для создания начального вида элемента."
                )
                return

            cropped_image_path = (
                self.main_window.screenshot_manager.capture_element_view(
                    element,
                    filename_prefix="initial_view",
                    source_pixmap=current_canvas_pixmap,
                )
            )
            if cropped_image_path:
                from screen_selector.cv.results.cv_saver import (
                    append_image_to_element_series,
                )

                append_image_to_element_series(
                    self.main_window,
                    element,
                    cropped_image_path,
                    "0",
                    "element_initial_view",
                    select_element_id=element.id,
                )
                if self.current_selected_element_id == element.id:
                    self._update_view_for_selected_element(element.id)
                logger.info(f"Начальный вид '0' добавлен для элемента {element.id}.")
            else:
                logger.warning(
                    f"Не удалось создать начальный вид для элемента {element_id}, capture_element_view вернул None."
                )

    def update_element_main_annotation(self, element_id: str, new_text: str):
        """Обновляет главную текстовую аннотацию для элемента и обновляет UI."""
        element = self.selection_manager.get_element_by_id(element_id)
        if element:
            if element.description_human != new_text:
                element.description_human = new_text
                # Если текущий выбранный элемент совпадает, обновляем отображение в InfoPanelView
                if self.current_selected_element_id == element_id:
                    self.view.set_main_annotation_display(new_text)

                if self.main_window:
                    self.main_window.mark_dirty()
        else:
            logger.warning(
                f"update_element_main_annotation: Элемент {element_id} не найден."
            )

    def clear_all_displays(self):
        """Очищает все отображения в панели информации (дерево и детали)."""
        logger.debug("InfoPanelController: Очистка всех отображений.")
        self.current_selected_element_id = None
        self.view.clear_all_ui()  # Используем новый метод из MainInfoPanelView
        self.element_selected_in_panel.emit(None)  # Уведомляем об отсутствии выбора

    def refresh_element_tree(self, select_element_id: Optional[str] = None):
        """Обновляет дерево элементов на основе текущего состояния GraphManager."""
        logger.debug("InfoPanelController: Обновление дерева элементов.")
        if not self.selection_manager:
            logger.error(
                "InfoPanelController: GraphManager (selection_manager) не инициализирован."
            )
            self.view.element_tree.update_tree({}, None)  # Очищаем дерево
            return

        # Получаем словарь элементов напрямую из атрибута GraphManager
        # GraphManager.elements это Dict[str, ScreenElement]
        all_elements_dict = self.selection_manager.elements

        # logger.debug(f"InfoPanelController: Получено {len(all_elements_dict)} элементов для дерева.")
        current_selected_id = getattr(
            self.selection_manager, "selected_element_id", None
        )
        self.view.element_tree.update_tree(all_elements_dict, current_selected_id)

        # Если select_element_id передан, выделяем его в дереве
        if select_element_id and select_element_id in all_elements_dict:
            self.view.element_tree.select_item_in_tree(select_element_id)
            # Также нужно убедиться, что панель деталей обновлена для этого элемента
            self._update_view_for_selected_element(select_element_id)
        elif not select_element_id and not self.selection_manager.selected_element_id:
            # Если ID не передан и в GraphManager ничего не выбрано, очищаем детали
            if self.current_selected_element_id:
                self.current_selected_element_id = None
                self.element_selected_in_panel.emit(None)
            self.view.clear_details_panel()
        elif select_element_id is None and self.selection_manager.selected_element_id:
            # ID не передан, но в GraphManager что-то выбрано, используем его
            selected_id_from_gm = self.selection_manager.selected_element_id
            if selected_id_from_gm in all_elements_dict:
                self.view.element_tree.select_item_in_tree(selected_id_from_gm)
                self._update_view_for_selected_element(selected_id_from_gm)
            else:
                # Выбранный в GM элемент не найден (маловероятно, но возможно)
                # Это может произойти, если элемент был удален, а selected_element_id в GM еще не сброшен
                # или сброшен на ID, которого уже нет в self.elements
                logger.warning(
                    f"InfoPanelController: Элемент {selected_id_from_gm} (выбранный в GraphManager) не найден в словаре элементов. Очистка деталей."
                )
                if (
                    self.current_selected_element_id
                ):  # Сбрасываем, если что-то было выбрано
                    self.current_selected_element_id = None
                    self.element_selected_in_panel.emit(None)
                self.view.clear_details_panel()

    def load_project_data(self, data: dict):
        pass
        # ... (существующий код)

