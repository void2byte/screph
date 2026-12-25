from typing import Optional, Tuple
from PySide6.QtWidgets import QApplication


class CommitPolicy:
    """Finalization policy for annotation text.

    Encapsulates the actions for the `main.recognition_mode` modes:
    - 0: Send the text through a signal, then hide the widget (the caller hides it)
    - 1: Copy to the clipboard and hide the widget (without sending a signal)
    - 2: Copy, clear the field and hide the widget (without sending a signal)

    The `apply` method returns a tuple `(handled, emit_text)`:
    - handled=True means that all actions were performed here and the caller need not do anything
    - handled=False means that the caller must perform the standard sending/hiding
    - emit_text: the text to send if handled=False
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

        # mode 0 (or other) — hand it to the caller: it will emit and hide itself
        return False, text
