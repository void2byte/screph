"""
Widget for displaying an element's image series.
"""

from __future__ import annotations

from ui_common.palette import make_secondary

import logging
from typing import Any, List

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QAction, QImage, QMouseEvent, QPalette, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.methods.core.output_modes import (
    output_display_label,
    output_kind_to_mode,
)
from ui_common.agent_ui_hooks import add_message_action
from ui_common.scroll_area import install_scroll_area_content_guard
from screen_selector.selector.ui.context_menu import popup_context_menu


logger = logging.getLogger(__name__)

THUMBNAIL_SIZE = QSize(128, 128)


def _thumbnail_transformation_mode(output_kind: Any) -> Qt.TransformationMode:
    if str(output_kind or "").strip().lower() == "mask":
        return Qt.TransformationMode.FastTransformation
    return Qt.TransformationMode.SmoothTransformation


def _prepare_thumbnail_pixmap(pixmap: QPixmap, output_kind: Any) -> QPixmap:
    if str(output_kind or "").strip().lower() != "mask" or pixmap.isNull():
        return pixmap
    opaque_grayscale = pixmap.toImage().convertToFormat(
        QImage.Format.Format_Grayscale8
    )
    return QPixmap.fromImage(opaque_grayscale)


def _add_entry_message(menu: QMenu, widget: QWidget, entry_ref: Any) -> None:
    identity = entry_ref.get("annotation_target_id") if isinstance(entry_ref, dict) else None
    add_message_action(menu, widget, [{"object_kind": "image_series_entry", "id": identity}])


class _OutputTile(QFrame):
    open_requested = Signal(str)
    make_primary_requested = Signal(object, str)
    delete_output_requested = Signal(str, str)

    def __init__(self, output_data: dict[str, Any], entry_ref: Any, parent=None):
        super().__init__(parent)
        self._output_data = dict(output_data or {})
        self._entry_ref = entry_ref
        self._init_ui()

    def _init_ui(self) -> None:
        self.setObjectName("InfoPanelOutputTile")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            """
            QFrame#InfoPanelOutputTile {
                border: 1px solid palette(mid);
                border-radius: 10px;
                background: palette(window);
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._preview_label = QLabel(self)
        self._preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_label.setStyleSheet(
            "background: palette(base); border-radius: 6px;"
        )
        layout.addWidget(self._preview_label, alignment=Qt.AlignmentFlag.AlignCenter)

        self._title_label = QLabel(self)
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_label.setWordWrap(True)
        self._retranslate_title()
        layout.addWidget(self._title_label)

        text = self._output_data.get("text")
        structured = self._output_data.get("structured_payload")
        if isinstance(structured, dict):
            from screen_selector.cv.pipeline.method_graph_ui.payload_browser import StructuredPayloadBrowser
            from screen_selector.cv.pipeline.method_graph_ui.payload_inspector import _extract_table_from_payload
            self._preview_label.setTextFormat(Qt.TextFormat.PlainText)
            self._preview_label.setText(str(structured.get("summary") or ""))
            self._preview_label.setWordWrap(True)
            self._preview_label.setMaximumWidth(320)
            preview = structured.get("preview_qimg")
            if self._output_data.get("kind") == "contours" and isinstance(preview, QImage) and not preview.isNull():
                self._preview_label.setPixmap(QPixmap.fromImage(preview).scaled(
                    THUMBNAIL_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                ))
                self._geometry_note = QLabel(self)
                self._geometry_note.setTextFormat(Qt.TextFormat.PlainText)
                self._geometry_note.setWordWrap(True)
                self._geometry_note.setMaximumWidth(320)
                self._retranslate_geometry_note()
                layout.addWidget(self._geometry_note)
            self._payload_browser = StructuredPayloadBrowser(self)
            self._payload_browser.setObjectName("InfoPanelStructuredOutput")
            self._payload_browser.setMinimumWidth(280)
            self._payload_browser.setMaximumHeight(220)
            table = _extract_table_from_payload(structured, default_key=str(self._output_data.get("kind") or ""))
            self._payload_browser.set_tables([table] if table is not None else [], empty_message=self.tr("Нет сохранённой таблицы результата"))
            layout.addWidget(self._payload_browser)
            contract = self._output_data.get("coordinate_contract")
            if isinstance(contract, dict) and contract:
                import json
                self._preview_label.setToolTip(json.dumps(contract, ensure_ascii=False, indent=2))
            return
        if isinstance(text, str):
            self._preview_label.setTextFormat(Qt.TextFormat.PlainText)
            self._preview_label.setText(
                text if text else self.tr("Пустой текст")
            )
            self._preview_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            self._preview_label.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            )
            self._preview_label.setWordWrap(True)
            self._preview_label.setFixedWidth(THUMBNAIL_SIZE.width())
            self._preview_label.setMinimumHeight(64)
            return

        self._preview_label.setFixedSize(THUMBNAIL_SIZE)
        image_path = str(self._output_data.get("image_path") or "").strip()
        from screen_selector.cv.image_artifacts.qt import load_qpixmap

        try:
            pixmap = load_qpixmap(image_path)
        except (ValueError, OSError):
            logger.exception("Could not resolve image-series thumbnail: %s", image_path)
            pixmap = QPixmap()
        if not pixmap.isNull():
            pixmap = _prepare_thumbnail_pixmap(
                pixmap,
                self._output_data.get("kind"),
            )
            self._preview_label.setPixmap(
                pixmap.scaled(
                    THUMBNAIL_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    _thumbnail_transformation_mode(self._output_data.get("kind")),
                )
            )
        else:
            placeholder = QPixmap(THUMBNAIL_SIZE)
            placeholder.fill(self.palette().color(QPalette.ColorRole.Base))
            self._preview_label.setPixmap(placeholder)
            if image_path:
                logger.warning("Failed to load thumbnail: %s", image_path)

    def _retranslate_title(self) -> None:
        kind = str(self._output_data.get("kind") or "").strip().lower()
        title = {
            "image": self.tr("Image"),
            "text": self.tr("Text"),
            "values": self.tr("Values"),
            "elements": self.tr("Elements"),
            "detections": self.tr("Detections"),
            "contours": self.tr("Contours"),
        }.get(
            kind,
            str(self._output_data.get("label") or "").strip()
            or output_display_label(kind),
        )
        if bool(self._output_data.get("is_primary")):
            primary = self.tr("основной")
            title = f"{title} [{primary}]"
        self._title_label.setText(title)

    def _retranslate_geometry_note(self) -> None:
        self._geometry_note.setText(self.tr(
            "Контур вписан в область просмотра. Координаты в таблице относятся к сохранённому выходному изображению."
        ))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(
            self, "_title_label"
        ):
            self._retranslate_title()
            if hasattr(self, "_geometry_note"):
                self._retranslate_geometry_note()
            if hasattr(self, "_payload_browser"):
                self._payload_browser.retranslate_ui()
                if not self._payload_browser._tables:
                    self._payload_browser.clear(self.tr("Нет сохранённой таблицы результата"))
            if self._output_data.get("text") == "":
                self._preview_label.setText(self.tr("Пустой текст"))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            image_path = str(self._output_data.get("image_path") or "").strip()
            if image_path:
                self.open_requested.emit(image_path)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        image_path = str(self._output_data.get("image_path") or "").strip()
        kind = str(self._output_data.get("kind") or "").strip().lower()
        output_mode = output_kind_to_mode(kind)
        run_id = str(self._output_data.get("cv_run_id") or "").strip()
        is_primary = bool(self._output_data.get("is_primary"))
        is_text = isinstance(self._output_data.get("text"), str) or isinstance(self._output_data.get("structured_payload"), dict)

        if image_path:
            open_action = QAction(self.tr("Открыть файл"), self)
            open_action.triggered.connect(lambda: self.open_requested.emit(image_path))
            menu.addAction(open_action)

        if not is_text and output_mode and not is_primary:
            primary_action = QAction(self.tr("Сделать основным"), self)
            primary_action.triggered.connect(
                lambda: self.make_primary_requested.emit(self._entry_ref, output_mode)
            )
            menu.addAction(primary_action)

        _add_entry_message(menu, self, self._entry_ref)

        if not is_text and run_id and kind:
            delete_action = QAction(self.tr("Убрать output"), self)
            delete_action.triggered.connect(
                lambda: self.delete_output_requested.emit(run_id, kind)
            )
            menu.addAction(delete_action)

        if not menu.actions():
            return
        popup_context_menu(menu, self.mapToGlobal(event.pos()))
        event.accept()


class _RunCard(QFrame):
    edit_annotation_requested = Signal(object)
    edit_run_note_requested = Signal(object)
    delete_entry_requested = Signal(object)
    open_image_requested = Signal(str)
    change_output_mode_requested = Signal(object, str)
    delete_output_requested = Signal(str, str)

    def __init__(self, card_data: dict[str, Any], parent=None):
        super().__init__(parent)
        self._card_data = dict(card_data or {})
        self._entry_ref = self._card_data.get("entry_ref")
        self._init_ui()

    def _init_ui(self) -> None:
        self.setObjectName("InfoPanelRunCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            """
            QFrame#InfoPanelRunCard {
                border: 1px solid palette(mid);
                border-radius: 12px;
                background: palette(window);
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)

        annotation = str(self._card_data.get("annotation") or self.tr("Без аннотации"))
        header_label = QLabel(annotation, self)
        header_label.setWordWrap(True)
        header_label.setStyleSheet("font-weight: 600;")
        header_row.addWidget(header_label, 1)

        if bool(self._card_data.get("annotation_needs_review")):
            review_badge = QLabel("!", self)
            review_badge.setObjectName("InfoPanelAnnotationReviewBadge")
            review_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            review_badge.setFixedSize(20, 20)
            review_badge.setStyleSheet(
                """
                QLabel#InfoPanelAnnotationReviewBadge {
                    border: 1px solid #d97706;
                    border-radius: 10px;
                    color: #d97706;
                    background: palette(alternate-base);
                    font-weight: 700;
                }
                """
            )
            header_row.addWidget(review_badge, 0)

        timestamp = str(self._card_data.get("timestamp") or "").split("T")[0]
        if timestamp:
            timestamp_label = QLabel(timestamp, self)
            make_secondary(timestamp_label)
            header_row.addWidget(timestamp_label, 0)

        outputs = list(self._card_data.get("outputs") or [])
        if outputs:
            count_label = QLabel(str(len(outputs)), self)
            count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            count_label.setFixedWidth(22)
            count_label.setStyleSheet(
                "border: 1px solid palette(mid); border-radius: 11px;"
            )
            header_row.addWidget(count_label, 0)

        layout.addLayout(header_row)

        human_note = str(self._card_data.get("human_note") or "").strip()
        if human_note:
            run_note_prefix = self.tr("Заметка CV run")
            run_note_label = QLabel(f"{run_note_prefix}: {human_note}", self)
            run_note_label.setWordWrap(True)
            make_secondary(run_note_label)
            layout.addWidget(run_note_label)

        outputs_row = QHBoxLayout()
        outputs_row.setContentsMargins(0, 0, 0, 0)
        outputs_row.setSpacing(8)
        for output_data in outputs:
            tile = _OutputTile(output_data, self._entry_ref, self)
            tile.open_requested.connect(self.open_image_requested)
            tile.make_primary_requested.connect(self.change_output_mode_requested)
            tile.delete_output_requested.connect(self.delete_output_requested)
            outputs_row.addWidget(tile, 0)
        outputs_row.addStretch(1)
        layout.addLayout(outputs_row)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        entry_ref_payload = self._entry_ref if isinstance(self._entry_ref, dict) else {}
        edit_action = QAction(self.tr("Редактировать аннотацию"), self)
        edit_action.triggered.connect(
            lambda: self.edit_annotation_requested.emit(self._entry_ref)
        )
        menu.addAction(edit_action)

        if str(entry_ref_payload.get("cv_run_id") or "").strip():
            note_action = QAction(self.tr("Редактировать заметку CV run"), self)
            note_action.triggered.connect(
                lambda: self.edit_run_note_requested.emit(self._entry_ref)
            )
            menu.addAction(note_action)

        _add_entry_message(menu, self, self._entry_ref)

        delete_action = QAction(self.tr("Удалить запись"), self)
        delete_action.triggered.connect(
            lambda: self.delete_entry_requested.emit(self._entry_ref)
        )
        menu.addAction(delete_action)

        popup_context_menu(menu, self.mapToGlobal(event.pos()))
        event.accept()


class ImageSeriesWidget(QWidget):
    add_current_view_requested = Signal()
    edit_annotation_requested = Signal(object)
    edit_run_note_requested = Signal(object)
    delete_entry_requested = Signal(object)
    delete_output_requested = Signal(str, str)
    open_image_requested = Signal(str)
    change_output_mode_requested = Signal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()

    def _init_ui(self):
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)

        self.image_series_label = QLabel(self.tr("Серия изображений элемента:"), self)
        self._layout.addWidget(self.image_series_label)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.cards_container = QWidget(self.scroll_area)
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(8)
        self.empty_label = QLabel(self.cards_container)
        self.empty_label.setObjectName("InfoPanelImageSeriesEmpty")
        self.empty_label.setWordWrap(True)
        self.empty_label.setContentsMargins(8, 8, 8, 8)
        self.cards_layout.addWidget(self.empty_label)
        self.cards_layout.addStretch(1)
        self.scroll_area.setWidget(self.cards_container)
        install_scroll_area_content_guard(self.scroll_area, self.cards_container)
        self.scroll_area.setMinimumHeight(90)
        self._layout.addWidget(self.scroll_area, 1)

        self.add_view_button = QPushButton(
            self.tr("Добавить текущий вид в серию"), self
        )
        self.add_view_button.clicked.connect(self.add_current_view_requested)
        self.add_view_button.setObjectName("InfoPanelAddCurrentView")
        self._layout.addWidget(self.add_view_button)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.image_series_label.setText(self.tr("Серия изображений элемента:"))
        self.add_view_button.setText(self.tr("Добавить текущий вид в серию"))
        self.empty_label.setText(
            self.tr("В серии пока нет изображений. Добавьте текущий вид кнопкой ниже.")
        )

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def update_list(self, image_series_data: List[dict]):
        while self.cards_layout.count() > 2:
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        self.empty_label.setVisible(not image_series_data)
        if not image_series_data:
            return

        for card_data in image_series_data:
            card = _RunCard(card_data, self.cards_container)
            card.edit_annotation_requested.connect(self.edit_annotation_requested)
            card.edit_run_note_requested.connect(self.edit_run_note_requested)
            card.delete_entry_requested.connect(self.delete_entry_requested)
            card.delete_output_requested.connect(self.delete_output_requested)
            card.open_image_requested.connect(self.open_image_requested)
            card.change_output_mode_requested.connect(self.change_output_mode_requested)
            self.cards_layout.insertWidget(self.cards_layout.count() - 2, card)

    def set_enabled_state(self, enabled: bool):
        self.image_series_label.setVisible(enabled)
        self.scroll_area.setEnabled(enabled)
        self.scroll_area.setVisible(enabled)
        self.add_view_button.setEnabled(enabled)
        if not enabled:
            self.update_list([])
