from typing import Optional, Tuple
from PySide6.QtWidgets import QApplication


class CommitPolicy:
    """Политика финализации текста аннотации.

    Инкапсулирует действия для режимов `main.recognition_mode`:
    - 0: Отправить текст через сигнал, затем скрыть виджет (скрытие делает вызывающий код)
    - 1: Скопировать в буфер обмена и скрыть виджет (без отправки сигнала)
    - 2: Скопировать, очистить поле и скрыть виджет (без отправки сигнала)

    Метод `apply` возвращает кортеж `(handled, emit_text)`:
    - handled=True означает, что все действия выполнены здесь, и вызывающему коду ничего не нужно делать
    - handled=False означает, что вызывающий код должен выполнить стандартную отправку/скрытие
    - emit_text: текст для отправки, если handled=False
    """

    @staticmethod
    def apply(widget, text: str, mode: int) -> Tuple[bool, Optional[str]]:
        text = (text or "").strip()

        if mode == 1:
            QApplication.clipboard().setText(text)
            if not widget.isHidden():
                widget.hide()
                widget.clearFocus()
                widget.releaseKeyboard()
            return True, None

        if mode == 2:
            QApplication.clipboard().setText(text)
            try:
                if (
                    getattr(widget, "model", None) is not None
                    and getattr(widget.model, "current_text", None) is not None
                ):
                    widget.model.current_text = ""
            except Exception:
                pass
            if not widget.isHidden():
                widget.hide()
                widget.clearFocus()
                widget.releaseKeyboard()
            return True, None

        # mode 0 (или иной) — отдаём на обработку вызывающему коду: он сделает emit и спрячется
        return False, text
