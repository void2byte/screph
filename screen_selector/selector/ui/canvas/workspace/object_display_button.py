"""Toolbar projection of the controller's element display scope."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt
from ui_common.icons import themed_icon
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QIcon,
    QKeySequence,
)
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.domain.canvas_object_display import (
    CanvasObjectDisplayMode,
)
from screen_selector.selector.ui.canvas.controller import CanvasController


class CanvasObjectDisplayButton(QToolButton):
    """Independent ordinary/dataset scopes on one split toolbar button."""

    def __init__(
        self,
        controller: CanvasController,
        *,
        shortcut_host: QWidget,
        parent: QWidget,
        local_state: SelectorLocalStateService | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("canvasWorkspaceObjectDisplayToggle")
        self._controller = controller
        self._local_state = local_state or SelectorLocalStateService()
        self.display_action = QAction(self)
        self.display_action.setObjectName("canvasObjectDisplayAction")
        self.display_action.setShortcut(QKeySequence("F6"))
        self.display_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.display_action.setShortcutVisibleInContextMenu(True)
        shortcut_host.addAction(self.display_action)
        self.dataset_display_action = QAction(self)
        self.dataset_display_action.setObjectName("canvasDatasetObjectDisplayAction")
        self.dataset_display_action.setCheckable(True)
        self.dataset_display_action.setShortcut(QKeySequence("Shift+F6"))
        self.dataset_display_action.setShortcutContext(
            Qt.ShortcutContext.WindowShortcut
        )
        self.dataset_display_action.setShortcutVisibleInContextMenu(True)
        shortcut_host.addAction(self.dataset_display_action)
        menu = QMenu(self)
        menu.setObjectName("canvasObjectDisplayMenu")
        self.scope_actions = {}
        group = QActionGroup(menu)
        group.setExclusive(True)
        for mode in (
            CanvasObjectDisplayMode.CURRENT_IMAGE,
            CanvasObjectDisplayMode.SELECTED_IMAGES,
            CanvasObjectDisplayMode.ALL,
        ):
            action = QAction(menu)
            action.setObjectName(f"canvasObjectScope_{mode.value}")
            action.setCheckable(True)
            action.setData(mode.value)
            group.addAction(action)
            menu.addAction(action)
            self.scope_actions[mode] = action
        group.triggered.connect(
            lambda action: controller.set_object_display_mode(action.data())
        )
        menu.addSeparator()
        menu.addAction(self.dataset_display_action)
        from .authoring_filter_menu import add_authoring_filter_menu

        add_authoring_filter_menu(menu, controller)
        self.setMenu(menu)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.setDefaultAction(self.display_action)
        self.setAutoRaise(True)
        self.setIconSize(QSize(16, 16))
        self.setFixedSize(34, 22)
        controller.set_object_display_mode(
            self._local_state.load_canvas_object_display_mode()
        )
        controller.set_dataset_object_display_mode(
            self._local_state.load_canvas_dataset_object_display_mode()
        )
        self.display_action.triggered.connect(self._toggle)
        self.dataset_display_action.triggered.connect(self._toggle_dataset)
        controller.object_display_mode_changed.connect(self._mode_changed)
        controller.selected_images_changed.connect(self.retranslate_ui)
        controller.dataset_object_display_mode_changed.connect(
            self._dataset_mode_changed
        )
        self.retranslate_ui()

    def _toggle(self, _checked: bool = False) -> None:
        modes = tuple(self.scope_actions)
        index = modes.index(self._controller.object_display_mode)
        self._controller.set_object_display_mode(modes[(index + 1) % len(modes)])

    def _mode_changed(self, mode: str) -> None:
        self.retranslate_ui()
        self._local_state.save_canvas_object_display_mode(mode)

    def _toggle_dataset(self, include_other_images: bool) -> None:
        self._controller.set_dataset_object_display_mode(
            CanvasObjectDisplayMode.ALL
            if include_other_images
            else CanvasObjectDisplayMode.CURRENT_IMAGE
        )

    def _dataset_mode_changed(self, mode: str) -> None:
        self.retranslate_ui()
        self._local_state.save_canvas_dataset_object_display_mode(mode)

    def retranslate_ui(self) -> None:
        mode = self._controller.object_display_mode
        labels = {
            CanvasObjectDisplayMode.CURRENT_IMAGE: self.tr("Элементы текущего изображения"),
            CanvasObjectDisplayMode.SELECTED_IMAGES: self.tr("Элементы выбранных изображений"),
            CanvasObjectDisplayMode.ALL: self.tr("Элементы всех изображений"),
        }
        for scope, action in self.scope_actions.items():
            action.setText(labels[scope])
            action.setChecked(scope == mode)
        dataset_current = (
            self._controller.dataset_object_display_mode
            == CanvasObjectDisplayMode.CURRENT_IMAGE
        )
        self.dataset_display_action.setChecked(not dataset_current)
        ordinary = labels[mode]
        if not dataset_current:
            datasets = self.tr("Элементы датасетов: все изображения")
        elif mode != CanvasObjectDisplayMode.ALL:
            datasets = self.tr("Элементы датасетов: текущее изображение")
        else:
            datasets = self.tr("Элементы датасетов: текущее изображение и связанные")
        shortcut = self.display_action.shortcut().toString(
            QKeySequence.SequenceFormat.NativeText
        )
        dataset_shortcut = self.dataset_display_action.shortcut().toString(
            QKeySequence.SequenceFormat.NativeText
        )
        tooltip = self.tr(
            "{ordinary} ({ordinary_shortcut})\n{datasets} ({dataset_shortcut})\n"
            "F6: текущее → выбранные → все.\n"
            "Выбранные изображения — кадры и интервалы, выделенные на таймлайне.\n"
            "Отдельно скрытые объекты остаются скрытыми."
        ).format(
            ordinary=ordinary,
            ordinary_shortcut=shortcut,
            datasets=datasets,
            dataset_shortcut=dataset_shortcut,
        )
        if (mode == CanvasObjectDisplayMode.SELECTED_IMAGES
                and not self._controller.selected_image_ranges_by_source):
            tooltip += "\n" + self.tr("На таймлайне не выбраны изображения.")
        self.display_action.setText(ordinary)
        self.dataset_display_action.setText(self.tr("Показывать другие изображения датасетов"))
        self.display_action.setToolTip(tooltip)
        self.dataset_display_action.setToolTip(tooltip)
        self.display_action.setStatusTip(tooltip.replace("\n", " · "))
        self.dataset_display_action.setStatusTip(self.display_action.statusTip())
        self.setAccessibleName(self.tr("Отображение элементов"))
        self.setAccessibleDescription(tooltip)
        self.display_action.setIcon(self._scope_icon(mode == CanvasObjectDisplayMode.CURRENT_IMAGE))

    def _scope_icon(self, current: bool) -> QIcon:
        return themed_icon("image" if current else "copy")

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.LanguageChange, QEvent.Type.PaletteChange):
            if hasattr(self, "dataset_display_action"):
                self.retranslate_ui()
