class UiStateController:
    """Унифицирует простые действия управления состоянием UI для VA.

    Избегает дублирования вызовов show_text_edit/resize/placeholder и стилей кнопки.
    """

    def ensure_text_visible(
        self, view, min_height: int = 150, placeholder: str | None = None
    ) -> None:
        try:
            if hasattr(view, "show_text_edit"):
                view.show_text_edit(True)
            if hasattr(view, "setMinimumHeight"):
                view.setMinimumHeight(min_height)
            if hasattr(view, "resize"):
                view.resize(view.width(), min_height)
            if placeholder and hasattr(view, "set_placeholder_text"):
                view.set_placeholder_text(placeholder)
        except Exception:
            pass

    def show_input_mode(self, view) -> None:
        try:
            if hasattr(view, "show_text_edit"):
                view.show_text_edit(False)
        except Exception:
            pass

    def set_recording_style(self, view, is_recording: bool) -> None:
        try:
            if hasattr(view, "_update_record_button_style"):
                view._update_record_button_style(is_recording)
        except Exception:
            pass
