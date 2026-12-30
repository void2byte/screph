"""A non-owning presentation shell around one canvas scroll area."""

from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationDisplayMode,
)
from ui_common.assets import load_icon



def _interface_is_russian() -> bool:
    """Whether captions are shown in their source language."""
    try:
        from i18n.translation_manager import get_translation_manager

        return str(get_translation_manager().current_language or "ru").lower().startswith("ru")
    except Exception:
        # No translation manager (a widget on its own): the source language.
        return True

class PaneTitleEdit(QLineEdit):
    """Editable pane name that stays readable from its first letter.

    A line edit is sized for seventeen narrow characters and scrolls to the
    cursor, so a name set by code showed only its tail. The width follows the
    text up to the header limit; outside editing the beginning is shown.
    """

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.textEdited.connect(self._fit_width)
        self._fit_width()
        self.setCursorPosition(0)

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit_width()
        if not self.hasFocus():
            self.setCursorPosition(0)

    def setMaximumWidth(self, width: int) -> None:
        super().setMaximumWidth(width)
        self._fit_width()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.setCursorPosition(0)

    def _fit_width(self, *_args) -> None:
        margins = self.textMargins()
        needed = (
            self.fontMetrics().horizontalAdvance(self.text())
            + margins.left() + margins.right() + 16
        )
        self.setMinimumWidth(min(self.maximumWidth(), max(60, needed)))


class CanvasPaneWidget(QWidget):
    """Compose one existing canvas view and scroll area without replacing either.

    The pane is deliberately presentation-only.  Domain data, interaction state and
    persistence continue to belong to the existing canvas/controller pair.
    """

    PRIMARY_PANE_ID = "primary"

    activated = Signal(str)
    close_requested = Signal(str)
    linked_changed = Signal(str, bool)
    presentation_selected = Signal(str)
    presentation_display_mode_changed = Signal(str, str)
    configure_cv_requested = Signal(str)
    settings_requested = Signal(str)

    def __init__(
        self,
        *,
        pane_id: str,
        canvas_view: QWidget,
        scroll_area: QScrollArea,
        presentation_status: object | None = None,
        read_only: bool = False,
        linked: bool = True,
        label: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        normalized_id = str(pane_id or "").strip()
        if not normalized_id:
            raise ValueError("pane_id must be a non-empty string")
        if canvas_view is None:
            raise ValueError("canvas_view is required")
        if scroll_area is None:
            raise ValueError("scroll_area is required")

        current_widget = scroll_area.widget()
        if current_widget is None:
            scroll_area.setWidget(canvas_view)
        elif current_widget is not canvas_view:
            raise ValueError("scroll_area must contain canvas_view")
        scroll_area.setWidgetResizable(False)

        self._pane_id = normalized_id
        self._canvas_view = canvas_view
        self._scroll_area = scroll_area
        self._presentation_status = presentation_status
        self._read_only = bool(read_only)
        self._linked = True if normalized_id == self.PRIMARY_PANE_ID else bool(linked)
        self._presentation_processing_enabled = False
        self._duplicate_settings_managed = False
        self._layout_header_visible = False
        identity_setter = getattr(canvas_view, "set_projection_identity", None)
        if callable(identity_setter):
            identity_setter(normalized_id, read_only=self._read_only)

        self.setObjectName(f"canvasPane_{normalized_id}")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFocusProxy(scroll_area)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self.header = QWidget(self)
        self.header.setObjectName(f"canvasPaneHeader_{normalized_id}")
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(0)
        self.title_label = PaneTitleEdit(
            str(
                label
                or QCoreApplication.translate(
                    "CanvasPaneWidget", "Представление изображения"
                )
            ),
            self.header,
        )
        self.title_label.setMaximumWidth(140)
        self.title_label.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget", "Название этого окна сравнения. Его можно изменить."
            )
        )
        header_layout.addWidget(self.title_label)
        self.presentation_selector = QComboBox(self.header)
        self.presentation_selector.setObjectName(
            f"canvasPresentationSelector_{normalized_id}"
        )
        self.presentation_selector.setMinimumContentsLength(12)
        self.presentation_selector.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget",
                "Выберите исходное, обработанное или диагностическое представление для этого окна.",
            )
        )
        self.presentation_selector.currentIndexChanged.connect(
            self._on_presentation_selected
        )
        header_layout.addWidget(self.presentation_selector)
        self.presentation_display_selector = QComboBox(self.header)
        self.presentation_display_selector.setObjectName(
            f"canvasPresentationDisplayMode_{normalized_id}"
        )
        display_modes = (
            (
                QCoreApplication.translate("CanvasPaneWidget", "Результат"),
                CanvasPresentationDisplayMode.RESULT,
                QCoreApplication.translate(
                    "CanvasPaneWidget",
                    "Показать данные представления для обработки как самостоятельное изображение. Маска отображается без исходного изображения.",
                ),
            ),
            (
                QCoreApplication.translate("CanvasPaneWidget", "Градации серого"),
                CanvasPresentationDisplayMode.GRAYSCALE,
                QCoreApplication.translate(
                    "CanvasPaneWidget",
                    "Показать только яркость результата обработки без изменения сохранённых данных.",
                ),
            ),
            (
                QCoreApplication.translate("CanvasPaneWidget", "Инверсия"),
                CanvasPresentationDisplayMode.INVERTED,
                QCoreApplication.translate(
                    "CanvasPaneWidget",
                    "Инвертировать цвета результата только для просмотра на этом канвасе.",
                ),
            ),
            (
                QCoreApplication.translate("CanvasPaneWidget", "Псевдоцвет"),
                CanvasPresentationDisplayMode.FALSE_COLOR,
                QCoreApplication.translate(
                    "CanvasPaneWidget",
                    "Раскрасить яркость результата от синего к красному для визуального поиска слабых различий.",
                ),
            ),
        )
        for label_text, mode, tooltip in display_modes:
            self.presentation_display_selector.addItem(label_text, mode.value)
            self.presentation_display_selector.setItemData(
                self.presentation_display_selector.count() - 1,
                tooltip,
                Qt.ItemDataRole.ToolTipRole,
            )
        self.presentation_display_selector.setCurrentIndex(0)
        self.presentation_display_selector.setEnabled(False)
        self.presentation_display_selector.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget",
                "Способ отображения выбранного представления обработки на этом холсте.",
            )
        )
        self.presentation_display_selector.currentIndexChanged.connect(
            self._on_presentation_display_selected
        )
        header_layout.addWidget(self.presentation_display_selector)
        header_layout.addStretch(1)
        self.link_button = QToolButton(self.header)
        self.link_button.setCheckable(True)
        self.link_button.setChecked(self._linked)
        self.link_button.setEnabled(self._pane_id != self.PRIMARY_PANE_ID)
        self.link_button.toggled.connect(self._on_link_toggled)
        header_layout.addWidget(self.link_button)
        self.read_only_badge = QLabel(
            QCoreApplication.translate("CanvasPaneWidget", "Только чтение"), self.header
        )
        self.read_only_badge.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget",
                "В этом окне разрешены просмотр и навигация, но не изменение разметки.",
            )
        )
        self.read_only_badge.setVisible(self._read_only)
        header_layout.addWidget(self.read_only_badge)
        self.status_badge = QLabel("", self.header)
        self.status_badge.setObjectName(f"canvasPresentationStatus_{normalized_id}")
        self.status_badge.hide()
        header_layout.addWidget(self.status_badge)
        self.configure_cv_button = QToolButton(self.header)
        self.configure_cv_button.setObjectName(f"canvasConfigureCv_{normalized_id}")
        self.configure_cv_button.setIcon(load_icon("action_cv_settings.svg"))
        self.configure_cv_button.setIconSize(QSize(16, 16))
        self.configure_cv_button.setFixedSize(24, 22)
        self.configure_cv_button.setAutoRaise(True)
        self.configure_cv_button.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget",
                "Открыть отдельную схему обработки всего изображения для этого представления.",
            )
        )
        self.configure_cv_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasPaneWidget", "Настроить обработку представления"
            )
        )
        self.configure_cv_button.clicked.connect(
            lambda: self.configure_cv_requested.emit(self._pane_id)
        )
        self.configure_cv_button.hide()
        header_layout.addWidget(self.configure_cv_button)
        self.settings_button = QToolButton(self.header)
        self.settings_button.setObjectName(f"canvasPaneSettings_{normalized_id}")
        self.settings_button.setFixedSize(20, 20)
        self.settings_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.settings_button.setIcon(load_icon("settings_va.svg"))
        self.settings_button.setIconSize(QSize(14, 14))
        self.settings_button.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget", "Открыть настройки этого представления изображения"
            )
        )
        self.settings_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasPaneWidget", "Настройки представления изображения"
            )
        )
        self.settings_button.setStyleSheet(
            "QToolButton {"
            " background-color: palette(button);"
            " color: palette(button-text);"
            " border-radius: 10px;"
            " border: none;"
            "}"
        )
        self.settings_button.clicked.connect(
            lambda: self.settings_requested.emit(self._pane_id)
        )
        header_layout.addWidget(self.settings_button)
        self.activate_button = QToolButton(self.header)
        self.activate_button.setIcon(load_icon("action_activate_view.svg"))
        self.activate_button.setIconSize(QSize(16, 16))
        self.activate_button.setFixedSize(24, 22)
        self.activate_button.setAutoRaise(True)
        self.activate_button.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget",
                "Сделать это окно активным для навигации, области обработки и инструментов холста.",
            )
        )
        self.activate_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasPaneWidget", "Активировать представление изображения"
            )
        )
        self.activate_button.clicked.connect(lambda: self.activated.emit(self._pane_id))
        header_layout.addWidget(self.activate_button)
        self.close_button = QToolButton(self.header)
        self.close_button.setIcon(load_icon("close_va.svg"))
        self.close_button.setIconSize(QSize(16, 16))
        self.close_button.setFixedSize(24, 22)
        self.close_button.setAutoRaise(True)
        self.close_button.setEnabled(self._pane_id != "primary")
        self.close_button.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget",
                "Закрыть это дублирующее окно, не удаляя представление.",
            )
            if self._pane_id != "primary"
            else QCoreApplication.translate(
                "CanvasPaneWidget", "Основное окно канваса закрыть нельзя."
            )
        )
        self.close_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasPaneWidget", "Закрыть дублирующее представление изображения"
            )
        )
        self.close_button.clicked.connect(
            lambda: self.close_requested.emit(self._pane_id)
        )
        header_layout.addWidget(self.close_button)
        self._refresh_link_text()
        self.header.hide()

        # The navigation of a pane (its image history) stays visible in every
        # layout, while the header with the pane options is shown only when the
        # workspace is split. Both share one row above the canvas.
        self.top_row = QWidget(self)
        self.top_row.setObjectName(f"canvasPaneTopRow_{normalized_id}")
        self._top_row_layout = QHBoxLayout(self.top_row)
        self._top_row_layout.setContentsMargins(0, 0, 0, 0)
        self._top_row_layout.setSpacing(0)
        self._top_row_layout.addWidget(self.header, 1)
        self._top_row_layout.addStretch(0)
        self.scale_label = QLabel(self.top_row)
        self.scale_label.setObjectName(f"canvasPaneScale_{normalized_id}")
        self.scale_label.setContentsMargins(6, 0, 6, 0)
        self.scale_label.setToolTip(QCoreApplication.translate("CanvasPaneWidget", "Масштаб изображения"))
        self._top_row_layout.addWidget(self.scale_label)
        if hasattr(canvas_view, "view_state_changed"):
            canvas_view.view_state_changed.connect(self._show_scale)
            self._show_scale()
        self.navigation_widget: QWidget | None = None
        self.top_row.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.top_row)
        layout.addWidget(scroll_area, 1)

    @property
    def pane_id(self) -> str:
        return self._pane_id

    @property
    def canvas_view(self) -> QWidget:
        return self._canvas_view

    @property
    def scroll_area(self) -> QScrollArea:
        return self._scroll_area

    @property
    def presentation_status(self) -> object | None:
        return self._presentation_status

    @property
    def read_only(self) -> bool:
        return self._read_only

    @property
    def linked(self) -> bool:
        return self._linked

    def set_presentation_status(self, status: object | None) -> None:
        self._presentation_status = status

    def set_presentation_choices(
        self,
        choices: tuple[tuple[str, str], ...],
        current_id: str = "",
    ) -> None:
        self.presentation_selector.blockSignals(True)
        self.presentation_selector.clear()
        selected = -1
        for index, (presentation_id, label) in enumerate(choices):
            self.presentation_selector.addItem(str(label), str(presentation_id))
            if presentation_id == current_id:
                selected = index
        if selected >= 0:
            self.presentation_selector.setCurrentIndex(selected)
        self.presentation_selector.blockSignals(False)

    def set_current_presentation(self, presentation_id: str) -> None:
        index = self.presentation_selector.findData(str(presentation_id or ""))
        if index >= 0 and index != self.presentation_selector.currentIndex():
            self.presentation_selector.blockSignals(True)
            self.presentation_selector.setCurrentIndex(index)
            self.presentation_selector.blockSignals(False)

    @property
    def presentation_display_mode(self) -> str:
        value = self.presentation_display_selector.currentData()
        return str(value or CanvasPresentationDisplayMode.RESULT.value)

    def set_presentation_display_mode(self, mode: str) -> None:
        try:
            normalized = CanvasPresentationDisplayMode(str(mode)).value
        except ValueError:
            normalized = CanvasPresentationDisplayMode.RESULT.value
        index = self.presentation_display_selector.findData(normalized)
        if index >= 0 and index != self.presentation_display_selector.currentIndex():
            self.presentation_display_selector.blockSignals(True)
            self.presentation_display_selector.setCurrentIndex(index)
            self.presentation_display_selector.blockSignals(False)
        setter = getattr(self._canvas_view, "set_presentation_display_mode", None)
        if callable(setter):
            setter(normalized)

    def set_presentation_display_available(self, available: bool) -> None:
        self.presentation_display_selector.setEnabled(bool(available))

    @staticmethod
    def _badge_caption(code: str) -> str:
        """The caption of a presentation kind or status code.

        The owner passes the stable codes of ``CanvasPresentationKind`` and
        ``CanvasPresentationStatus``; shown raw, the pane header read
        "source" in every language. An unknown code is shown as it is. So is
        a known code whose caption has no translation yet in an interface
        that is not Russian: the code reads better there than Russian text.
        """
        translate = QCoreApplication.translate
        sources = {
            "source": QT_TRANSLATE_NOOP("CanvasPaneWidget", "Исходное"),
            "display_transform": QT_TRANSLATE_NOOP("CanvasPaneWidget", "Преобразование показа"),
            "raster_artifact": QT_TRANSLATE_NOOP("CanvasPaneWidget", "Результат"),
            "mask_overlay": QT_TRANSLATE_NOOP("CanvasPaneWidget", "Маска"),
            "pair_composite": QT_TRANSLATE_NOOP("CanvasPaneWidget", "Сравнение пары"),
            "processed_raster": QT_TRANSLATE_NOOP("CanvasPaneWidget", "Обработанное"),
            "frozen_inspection": QT_TRANSLATE_NOOP("CanvasPaneWidget", "Снимок инспекции"),
            "loading": QT_TRANSLATE_NOOP("CanvasPaneWidget", "загрузка"),
            "stale": QT_TRANSLATE_NOOP("CanvasPaneWidget", "устарело"),
            "invalid": QT_TRANSLATE_NOOP("CanvasPaneWidget", "недействительно"),
            "error": QT_TRANSLATE_NOOP("CanvasPaneWidget", "ошибка"),
            "unavailable": QT_TRANSLATE_NOOP("CanvasPaneWidget", "недоступно"),
        }
        source = sources.get(code)
        if source is None:
            return code
        caption = translate("CanvasPaneWidget", source)
        if caption == source and not _interface_is_russian():
            return code.replace("_", " ")
        return caption

    def set_status_badges(self, badges: tuple[str, ...], issues=()) -> None:
        self._status_badge_codes = tuple(str(item) for item in badges if item)
        text = " · ".join(self._badge_caption(code) for code in self._status_badge_codes)
        self.status_badge.setText(text)
        tooltip = "\n".join(str(getattr(issue, "message", issue)) for issue in issues)
        self.status_badge.setToolTip(tooltip)
        self.status_badge.setVisible(bool(text))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            codes = getattr(self, "_status_badge_codes", ())
            if codes:
                self.status_badge.setText(" · ".join(self._badge_caption(code) for code in codes))
        super().changeEvent(event)

    def _show_scale(self, *_state) -> None:
        self.scale_label.setText(f"{self._canvas_view.scale_factor * 100:.0f} %")

    def set_header_visible(self, visible: bool) -> None:
        self._layout_header_visible = bool(visible)
        self._refresh_header_visibility()

    def set_presentation_processing_enabled(self, enabled: bool) -> None:
        self._presentation_processing_enabled = bool(enabled)
        self.configure_cv_button.setVisible(
            self._presentation_processing_enabled
            and not self._duplicate_settings_managed
        )
        self._refresh_header_visibility()

    def set_duplicate_settings_managed(self, managed: bool) -> None:
        """Move editable pane options into the shared duplicate settings widget."""

        self._duplicate_settings_managed = bool(managed)
        self.title_label.setReadOnly(self._duplicate_settings_managed)
        for widget in (
            self.presentation_selector,
            self.presentation_display_selector,
            self.link_button,
        ):
            widget.setVisible(not self._duplicate_settings_managed)
        self.configure_cv_button.setVisible(
            self._presentation_processing_enabled
            and not self._duplicate_settings_managed
        )
        self._refresh_header_visibility()

    def set_navigation_widget(self, widget: QWidget | None) -> None:
        """Place the pane's own navigation at the start of the top row."""

        if self.navigation_widget is widget:
            return
        if self.navigation_widget is not None:
            self._top_row_layout.removeWidget(self.navigation_widget)
            self.navigation_widget.hide()
            self.navigation_widget.setParent(None)
        self.navigation_widget = widget
        if widget is not None:
            widget.setParent(self.top_row)
            self._top_row_layout.insertWidget(0, widget)
            widget.show()
        self._refresh_header_visibility()

    def set_status_widget(self, widget: QWidget) -> None:
        """Place a line that takes only the free room of the top row, before the scale."""
        self._top_row_layout.insertWidget(self._top_row_layout.indexOf(self.scale_label), widget)

    def add_row(self, widget: QWidget) -> None:
        """Place a line of its own between the top row and the image."""
        self.layout().insertWidget(1, widget)

    def _refresh_header_visibility(self) -> None:
        self.header.setVisible(
            self._layout_header_visible
            or self._duplicate_settings_managed
            or (
                self._presentation_processing_enabled
                and not self._duplicate_settings_managed
            )
        )
        if hasattr(self, "top_row"):
            self.top_row.setVisible(
                not self.header.isHidden() or self.navigation_widget is not None
            )

    def set_linked(self, linked: bool) -> None:
        linked = True if self._pane_id == self.PRIMARY_PANE_ID else bool(linked)
        if linked == self._linked:
            return
        self._linked = linked
        self.link_button.blockSignals(True)
        self.link_button.setChecked(linked)
        self.link_button.blockSignals(False)
        self._refresh_link_text()
        self.linked_changed.emit(self._pane_id, linked)

    def set_active(self, active: bool) -> None:
        self.setProperty("activePane", bool(active))
        self.activate_button.setEnabled(not bool(active))
        self.style().unpolish(self)
        self.style().polish(self)

    def _on_link_toggled(self, checked: bool) -> None:
        if self._pane_id == self.PRIMARY_PANE_ID:
            self.link_button.blockSignals(True)
            self.link_button.setChecked(True)
            self.link_button.blockSignals(False)
            self._linked = True
            self._refresh_link_text()
            return
        self._linked = bool(checked)
        self._refresh_link_text()
        self.linked_changed.emit(self._pane_id, self._linked)

    def _on_presentation_selected(self, index: int) -> None:
        presentation_id = self.presentation_selector.itemData(index)
        if presentation_id:
            self.presentation_selected.emit(str(presentation_id))

    def _on_presentation_display_selected(self, index: int) -> None:
        mode = self.presentation_display_selector.itemData(index)
        if not mode:
            return
        setter = getattr(self._canvas_view, "set_presentation_display_mode", None)
        if callable(setter):
            setter(str(mode))
        self.presentation_display_mode_changed.emit(self._pane_id, str(mode))

    def _refresh_link_text(self) -> None:
        self.link_button.setText("")
        self.link_button.setIcon(
            load_icon("action_link.svg" if self._linked else "action_unlink.svg")
        )
        self.link_button.setIconSize(QSize(16, 16))
        self.link_button.setFixedSize(24, 22)
        self.link_button.setAutoRaise(True)
        if self._pane_id == self.PRIMARY_PANE_ID:
            self.link_button.setToolTip(
                QCoreApplication.translate(
                    "CanvasPaneWidget",
                    "Основное окно A всегда синхронизировано с группой",
                )
            )
            self.link_button.setAccessibleName(
                QCoreApplication.translate(
                    "CanvasPaneWidget", "Навигация представления связана"
                )
            )
            return
        self.link_button.setToolTip(
            QCoreApplication.translate(
                "CanvasPaneWidget",
                "Масштаб и положение синхронизируются с другими связанными окнами. Нажмите, чтобы отключить.",
            )
            if self._linked
            else QCoreApplication.translate(
                "CanvasPaneWidget",
                "Масштаб и положение изменяются независимо. Нажмите, чтобы связать окна.",
            )
        )
        self.link_button.setAccessibleName(
            QCoreApplication.translate(
                "CanvasPaneWidget", "Отвязать навигацию представления"
            )
            if self._linked
            else QCoreApplication.translate(
                "CanvasPaneWidget", "Связать навигацию представления"
            )
        )
