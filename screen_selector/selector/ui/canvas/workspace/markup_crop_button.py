"""Canvas switch: show the current image cropped to its markup.

The switch pins the choice of the image shown on Canvas. The timeline has the
switch for all images; it does not change a pinned image.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QToolButton, QWidget

from ui_common.compact_icons import set_compact_icon


class CanvasMarkupCropButton(QToolButton):
    def __init__(self, crop_view, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("canvasWorkspaceMarkupCrop")
        self._crop_view = crop_view
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setIconSize(QSize(16, 16))
        self.setFixedSize(24, 22)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.follow_all_action = QAction(self)
        self.follow_all_action.setObjectName("canvasMarkupCropFollowAllImages")
        self.follow_all_action.triggered.connect(
            lambda _checked=False: self._crop_view.set_current_image(None))
        self.addAction(self.follow_all_action)
        self.clicked.connect(self._crop_view.set_current_image)
        crop_view.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        view = self._crop_view
        has_image = bool(view.current_image_key())
        pinned = view.current_image_choice() is not None
        cropped = view.current_image_cropped()
        self.setEnabled(has_image)
        self.setChecked(has_image and cropped)
        lines = [self.tr(
            "Показывать это изображение обрезанным по разметке: остаётся область вокруг рамок с отступом "
            "не меньше 20 пикселей. Изображение и координаты разметки не меняются.")]
        if has_image and not view.current_image_has_markup():
            lines.append(self.tr("У этого изображения нет разметки, поэтому оно показано целиком."))
        if pinned:
            lines.append(self.tr(
                "Для этого изображения выбор сделан отдельно: переключатель всех изображений на таймлайне "
                "его не меняет. Вернуть общий выбор можно в контекстном меню."))
        else:
            lines.append(self.tr(
                "Сейчас изображение следует переключателю всех изображений на таймлайне. Нажатие задаёт "
                "выбор только для этого изображения."))
        set_compact_icon(self, self.tr("Только разметка: это изображение"), glyph="markup-crop",
                         tooltip="\n".join(lines))
        self.follow_all_action.setText(self.tr("Как у всех изображений"))
        self.follow_all_action.setEnabled(pinned)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "follow_all_action"):
            self.refresh()
