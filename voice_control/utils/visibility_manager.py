from PySide6.QtCore import Qt


class VisibilityManager:
    """Utilities for managing visibility and returning focus.

    Minimises duplication of the code that hides/releases the keyboard
    and returns focus to the parent window.
    """

    @staticmethod
    def hide_and_release(widget) -> None:
        try:
            if not widget.isHidden():
                widget.hide()
        except Exception:
            pass
        try:
            widget.releaseKeyboard()
        except Exception:
            pass
        try:
            widget.clearFocus()
        except Exception:
            pass

    @staticmethod
    def return_focus(widget) -> None:
        try:

            def _is_selector_main_window(w):
                try:
                    mod = getattr(w.__class__, "__module__", "")
                    return mod == "screen_selector.selector.main_window"
                except Exception:
                    return False

            def _is_selector_family(w):
                try:
                    mod = getattr(w.__class__, "__module__", "")
                    name = w.__class__.__name__
                    objn = w.objectName() if hasattr(w, "objectName") else ""
                    if isinstance(objn, str):
                        objn_l = objn.lower()
                    else:
                        objn_l = ""
                    return (
                        "screen_selector" in mod
                        or "screen_selector" in name.lower()
                        or "screen_selector" in objn_l
                    )
                except Exception:
                    return False

            target = None
            top = widget.window()
            if top and top != widget and _is_selector_main_window(top):
                target = top
            else:
                p = widget.parentWidget()
                while p:
                    if _is_selector_main_window(p) or _is_selector_family(p):
                        target = p.window() if hasattr(p, "window") else p
                        break
                    p = p.parentWidget()
            if target:
                target.setFocus(Qt.FocusReason.OtherFocusReason)
        except Exception:
            pass

    @staticmethod
    def hide_and_return_focus(widget) -> None:
        VisibilityManager.hide_and_release(widget)
        VisibilityManager.return_focus(widget)
