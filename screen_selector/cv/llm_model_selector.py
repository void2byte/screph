"""CV wrapper around the shared LLM role model selector."""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from llm.ui.role_model_selector import RoleLlmModelSelector


class CvLlmModelSelector(RoleLlmModelSelector):
    """Combo box that edits the shared LLM role selection for CV."""

    def __init__(self, parent: QWidget | None = None, *, settings_manager=None) -> None:
        super().__init__(
            parent,
            role="cv",
            settings_manager=settings_manager,
            empty_label=self.tr("CV-модель не выбрана"),
            tooltip=self.tr(
                "Модель, выбранная для CV. Этот же выбор используется auto-tune и Action CV разметкой."
            ),
            disable_when_empty=True,
        )
