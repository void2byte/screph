"""Public view contract for the compact presentation CV editor."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSize, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QLayout, QSizePolicy

from screen_selector.selector.application.presentation_processing_view_model import (
    PresentationProcessingViewState,
)
from ui_common.assets import load_icon


_BLOCKER_REASON_SOURCES = {
    "presentation_missing": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView", "представление больше не существует"
    ),
    "processing_state_invalid": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView", "состояние настроек обработки повреждено"
    ),
    "presentation_not_processed_raster": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView", "это не рабочее представление обработки"
    ),
    "input_exact_image_unavailable": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView",
        "исходные пиксели изображения недоступны",
    ),
    "presentation_stale": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView", "исходное изображение изменилось"
    ),
    "presentation_unavailable": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView", "представление пока недоступно"
    ),
    "processing_stale": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView", "исходное изображение изменилось"
    ),
    "processing_unavailable": QT_TRANSLATE_NOOP(
        "PresentationProcessingPanelView", "обработка пока недоступна"
    ),
}
_DEFAULT_BLOCKER_REASON_SOURCE = QT_TRANSLATE_NOOP(
    "PresentationProcessingPanelView", "не выполнены условия запуска обработки"
)


class PresentationProcessingPanelView:
    """Keep CVPanel implementation details outside the presentation stack."""

    def __init__(self, panel) -> None:
        self.panel = panel
        self._state: PresentationProcessingViewState | None = None
        self._configure_compact_editor()

    def apply_state(self, state: PresentationProcessingViewState) -> None:
        self._state = state
        panel = self.panel
        panel.apply_btn.setText(
            QCoreApplication.translate(
                "PresentationProcessingPanelView",
                "Обновляется…",
            )
            if state.running
            else QCoreApplication.translate(
                "PresentationProcessingPanelView",
                "Обновить",
            )
        )
        panel.apply_btn.setEnabled(state.can_apply)
        panel.apply_btn.setProperty("class", state.action_style)
        tooltip = self._action_tooltip(state)
        panel.apply_btn.setToolTip(tooltip)
        panel.apply_btn.setAccessibleDescription(tooltip)
        for control in (
            panel.mode_box,
            panel.single_method_box,
            panel.method_params_editor,
            panel.pipeline_editor,
            panel.reset_btn,
        ):
            control.setEnabled(state.editor_enabled)
        style = panel.apply_btn.style()
        if style is not None:
            style.unpolish(panel.apply_btn)
            style.polish(panel.apply_btn)

    def retranslate_ui(self) -> None:
        reset_tooltip = QCoreApplication.translate(
            "PresentationProcessingPanelView",
            "Сбросить параметры обработки",
        )
        self.panel.reset_btn.setText("")
        self.panel.reset_btn.setToolTip(reset_tooltip)
        self.panel.reset_btn.setAccessibleName(reset_tooltip)
        if self._state is not None:
            self.apply_state(self._state)

    @staticmethod
    def _action_tooltip(state: PresentationProcessingViewState) -> str:
        if state.can_apply:
            if state.processing_status.name == "ERROR":
                return QCoreApplication.translate(
                    "PresentationProcessingPanelView",
                    "Повторить обработку после ошибки.",
                )
            if state.dirty:
                return QCoreApplication.translate(
                    "PresentationProcessingPanelView",
                    "Применить изменённые настройки обработки к изображению этого представления.",
                )
            return QCoreApplication.translate(
                "PresentationProcessingPanelView",
                "Применить текущие настройки обработки к изображению этого представления.",
            )
        if state.running:
            return QCoreApplication.translate(
                "PresentationProcessingPanelView",
                "Обработка уже выполняется.",
            )
        reason_source = _BLOCKER_REASON_SOURCES.get(
            state.blocker,
            _DEFAULT_BLOCKER_REASON_SOURCE,
        )
        return QCoreApplication.translate(
            "PresentationProcessingPanelView",
            "Обновление недоступно: {reason} ({blocker}).",
        ).format(
            reason=QCoreApplication.translate(
                "PresentationProcessingPanelView",
                reason_source,
            ),
            blocker=state.blocker,
        )

    def _configure_compact_editor(self) -> None:
        panel = self.panel
        panel.setProperty("compactPresentationEditor", True)
        panel.setMinimumSize(0, 0)
        panel.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Maximum,
        )
        layout = panel.layout()
        if layout is not None:
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(4)
            layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        panel.mode_box.setMaximumWidth(180)
        panel.single_method_box.setMaximumWidth(240)
        panel.apply_to_full_image_chk.hide()
        panel.preview.hide()
        panel.metrics_label.hide()
        panel.apply_btn.setMaximumWidth(120)
        panel.apply_btn.setStyleSheet("""
            QPushButton[class="accent"] {
                background-color: #3b82f6;
                color: white;
                border: 1px solid #2563eb;
                border-radius: 5px;
                padding: 3px 10px;
                font-weight: 600;
            }
            QPushButton[class="accent"]:hover {
                background-color: #60a5fa;
            }
            QPushButton[class="accent"]:pressed {
                background-color: #2563eb;
            }
            QPushButton:disabled {
                background-color: palette(button);
                color: palette(mid);
                border: 1px solid palette(mid);
            }
            """)
        panel.reset_btn.setText("")
        panel.reset_btn.setIcon(load_icon("workspace_reset.svg"))
        panel.reset_btn.setIconSize(QSize(16, 16))
        panel.reset_btn.setFixedSize(26, 24)
        self.retranslate_ui()
        panel.method_params_editor.set_form_spacing(2)
        panel.pipeline_editor.configure_compact()
