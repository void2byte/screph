"""
Модуль для основного виджета панели информации.
"""

import logging

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGroupBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .element_properties_widget import ElementPropertiesWidget
from .element_tree_widget import ElementTreeWidget
from .image_series_widget import ImageSeriesWidget

logger = logging.getLogger(__name__)


class _VerticalResizeHandle(QFrame):
    dragged = Signal(int)

    def __init__(self, tooltip_text: str, parent=None):
        super().__init__(parent)
        self._last_global_y: int | None = None
        self.setObjectName("InfoPanelResizeHandle")
        self.setFixedHeight(8)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip(tooltip_text)
        self.setStyleSheet(
            """
            QFrame#InfoPanelResizeHandle {
                background: rgba(120, 132, 145, 95);
                border-top: 1px solid rgba(180, 188, 196, 90);
                border-bottom: 1px solid rgba(18, 22, 28, 150);
            }
            QFrame#InfoPanelResizeHandle:hover {
                background: rgba(120, 132, 145, 150);
            }
            """
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_global_y = int(event.globalPosition().y())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._last_global_y is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            current_y = int(event.globalPosition().y())
            delta = current_y - self._last_global_y
            if delta:
                self.dragged.emit(delta)
                self._last_global_y = current_y
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._last_global_y = None
        super().mouseReleaseEvent(event)


class MainInfoPanelView(QWidget):
    # Сигналы, которые будут передаваться контроллеру
    tree_element_selected = Signal(str)  # element_id
    main_annotation_text_changed = Signal(str)  # new_text
    add_current_view_to_series_requested = Signal()
    edit_image_annotation_requested = Signal(object)
    delete_image_entry_requested = Signal(object)
    delete_image_output_requested = Signal(str, str)
    open_image_file_requested = Signal(str)
    change_image_output_mode_requested = Signal(object, str)

    _SETTINGS_ORG = "Screph"
    _SETTINGS_APP = "SimplifiedSelector"
    _HEIGHT_KEYS = {
        "tree": "info_panel/tree_height",
        "properties": "info_panel/properties_height",
        "image_series": "info_panel/image_series_height",
    }
    _DEFAULT_HEIGHTS = {
        "tree": 220,
        "properties": 190,
        "image_series": 260,
    }
    _MIN_HEIGHTS = {
        "tree": 90,
        "properties": 110,
        "image_series": 140,
    }

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._section_heights = self._load_section_heights()
        self._init_ui()
        self._connect_signals()
        self._apply_section_heights()

    def _settings(self) -> QSettings:
        return QSettings(self._SETTINGS_ORG, self._SETTINGS_APP)

    def _load_section_heights(self) -> dict[str, int]:
        settings = self._settings()
        heights: dict[str, int] = {}
        for key, setting_key in self._HEIGHT_KEYS.items():
            raw_value = settings.value(setting_key)
            try:
                value = int(raw_value)
            except Exception:
                value = self._DEFAULT_HEIGHTS[key]
            heights[key] = max(self._MIN_HEIGHTS[key], value)
        return heights

    def _save_section_heights(self) -> None:
        try:
            settings = self._settings()
            for key, setting_key in self._HEIGHT_KEYS.items():
                settings.setValue(setting_key, int(self._section_heights[key]))
            settings.sync()
        except Exception:
            logger.debug("MainInfoPanelView: failed to save section heights")

    def _init_ui(self):
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)
        self.setLayout(self.main_layout)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        # Дерево элементов
        self.element_tree = ElementTreeWidget(self)
        self.element_tree.setMinimumHeight(self._MIN_HEIGHTS["tree"])
        self.element_tree.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.main_layout.addWidget(self.element_tree)

        self.tree_resize_handle = _VerticalResizeHandle(
            self.tr("Потяните, чтобы изменить высоту списка элементов."),
            self,
        )
        self.main_layout.addWidget(self.tree_resize_handle)

        # Группа для свойств элемента и серии изображений
        self.details_group = QGroupBox(self.tr("Детали элемента"), self)
        self.details_layout = QVBoxLayout(self.details_group)
        self.details_layout.setContentsMargins(0, 8, 0, 0)
        self.details_layout.setSpacing(0)

        self.element_properties = ElementPropertiesWidget(self.details_group)
        self.element_properties.setMinimumHeight(self._MIN_HEIGHTS["properties"])
        self.element_properties.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.details_layout.addWidget(self.element_properties)

        self.properties_resize_handle = _VerticalResizeHandle(
            self.tr("Потяните, чтобы изменить высоту блока свойств."),
            self.details_group,
        )
        self.details_layout.addWidget(self.properties_resize_handle)

        self.image_series = ImageSeriesWidget(self.details_group)
        self.image_series.setMinimumHeight(self._MIN_HEIGHTS["image_series"])
        self.image_series.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.details_layout.addWidget(self.image_series)

        self.image_series_resize_handle = _VerticalResizeHandle(
            self.tr("Потяните, чтобы изменить высоту блока серии изображений."),
            self.details_group,
        )
        self.details_layout.addWidget(self.image_series_resize_handle)

        self.main_layout.addWidget(self.details_group)

        self.clear_details_panel()  # Изначально детали скрыты/неактивны

    def _connect_signals(self):
        # От дерева элементов
        self.element_tree.item_selected.connect(self.tree_element_selected)

        # От свойств элемента
        self.element_properties.main_annotation_changed.connect(
            self.main_annotation_text_changed
        )

        # От серии изображений
        self.image_series.add_current_view_requested.connect(
            self.add_current_view_to_series_requested
        )
        self.image_series.edit_annotation_requested.connect(
            self.edit_image_annotation_requested
        )
        self.image_series.delete_entry_requested.connect(
            self.delete_image_entry_requested
        )
        self.image_series.delete_output_requested.connect(
            self.delete_image_output_requested
        )
        self.image_series.open_image_requested.connect(self.open_image_file_requested)
        self.image_series.change_output_mode_requested.connect(
            self.change_image_output_mode_requested
        )

        self.tree_resize_handle.dragged.connect(
            lambda delta: self._resize_section("tree", delta)
        )
        self.properties_resize_handle.dragged.connect(
            lambda delta: self._resize_section("properties", delta)
        )
        self.image_series_resize_handle.dragged.connect(
            lambda delta: self._resize_section("image_series", delta)
        )

    def _resize_section(self, key: str, delta: int) -> None:
        current_height = int(self._section_heights.get(key, self._DEFAULT_HEIGHTS[key]))
        next_height = max(self._MIN_HEIGHTS[key], current_height + int(delta))
        if next_height == current_height:
            return
        self._section_heights[key] = next_height
        self._apply_section_heights()
        self._save_section_heights()

    def _set_section_heights(self, **kwargs) -> None:
        for key, value in kwargs.items():
            if key not in self._section_heights or value is None:
                continue
            self._section_heights[key] = max(self._MIN_HEIGHTS[key], int(value))
        self._apply_section_heights()
        self._save_section_heights()

    def _apply_section_heights(self) -> None:
        self.element_tree.setFixedHeight(int(self._section_heights["tree"]))
        self.element_properties.setFixedHeight(int(self._section_heights["properties"]))
        self.image_series.setFixedHeight(int(self._section_heights["image_series"]))
        self._sync_container_height()

    def _sync_container_height(self) -> None:
        try:
            self.details_layout.activate()
        except Exception:
            pass

        if not self.details_group.isHidden():
            details_height = max(
                self.details_group.minimumSizeHint().height(),
                self.details_group.sizeHint().height(),
            )
            self.details_group.setFixedHeight(details_height)
        else:
            self.details_group.setFixedHeight(0)

        margins = self.main_layout.contentsMargins()
        total_height = margins.top() + margins.bottom() + self.element_tree.height()
        if not self.tree_resize_handle.isHidden():
            total_height += self.tree_resize_handle.height()
        if not self.details_group.isHidden():
            total_height += self.details_group.height()

        self.setMinimumHeight(total_height)
        self.resize(max(self.width(), self.minimumSizeHint().width()), total_height)
        self.updateGeometry()

    def update_element_tree_display(
        self, elements_data: dict, current_selected_id: str
    ):
        self.element_tree.update_tree(elements_data, current_selected_id)

    def select_element_in_tree_display(self, element_id: str):
        self.element_tree.select_item_in_tree(element_id)

    def set_main_annotation_display(self, text: str):
        self.element_properties.set_annotation_text(text)

    def update_image_series_display(self, image_series_data: list):
        self.image_series.update_list(image_series_data)
        self._sync_container_height()

    def clear_details_panel(self):
        """Очищает и деактивирует панель деталей (свойства и серия изображений)."""
        logger.debug("MainInfoPanelView: clear_details_panel called.")
        self.element_properties.set_annotation_text("")
        self.element_properties.set_enabled_state(False)
        self.image_series.update_list([])
        self.image_series.set_enabled_state(False)
        self.tree_resize_handle.setVisible(False)
        self.details_group.setVisible(False)
        self._sync_container_height()

    def show_details_panel(self):
        """Активирует и показывает панель деталей."""
        logger.debug("MainInfoPanelView: show_details_panel called.")
        self.element_properties.set_enabled_state(True)
        self.image_series.set_enabled_state(True)
        self.tree_resize_handle.setVisible(True)
        self.details_group.setVisible(True)
        self._apply_section_heights()

    def clear_all_ui(self):
        """Очищает дерево элементов и панель деталей."""
        if hasattr(
            self.element_tree, "update_tree"
        ):  # Предполагаем, что ElementTreeWidget имеет update_tree
            self.element_tree.update_tree(
                {}, None
            )  # Очищаем дерево, передавая пустые данные
        elif hasattr(
            self.element_tree, "clear"
        ):  # Альтернативный способ очистки, если есть метод clear
            self.element_tree.clear()
        self.clear_details_panel()  # Очищаем панель деталей
