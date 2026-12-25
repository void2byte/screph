"""Route a header click through selection back to the shared composer."""

import weakref

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid


def _live(ref):
    value = ref() if ref is not None else None
    return value if value is not None and isValid(value) else None


class QuickFeedback(QObject):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self._composers = []
        self._return_window = None
        self._return_focus = None

    def register_composer(self, view, return_to_chat):
        self._composers = [(ref, callback) for ref, callback in self._composers
                           if _live(ref) is not None and ref() is not view]
        self._composers.append((weakref.ref(view), return_to_chat))

    def _destination(self, *, create=True):
        self._composers = [(ref, callback) for ref, callback in self._composers
                           if _live(ref) is not None and not getattr(ref(), "_detached", False)]
        dialog = self.workspace._dialog
        explicit_agent = (dialog is not None and isValid(dialog) and dialog.isVisible()
                          and not dialog.is_support_destination)
        if not explicit_agent:
            for ref, callback in reversed(self._composers):
                if ref().isVisible():
                    return ref(), callback
        if dialog is None or not isValid(dialog):
            if not create:
                return None, None
            dialog = self.workspace.ensure_review()
        if dialog is None:
            return None, None
        if dialog.is_support_destination and dialog.chat is not None:
            return next((ref(), callback) for ref, callback in self._composers
                        if ref() is dialog.chat)
        dialog_ref = weakref.ref(dialog)

        def return_to_local(ids):
            current = _live(dialog_ref)
            if current is None or self.workspace._closed:
                return False
            self.workspace.show_review()
            if ids:
                current.insert_context_references(ids)
            current.editor.setFocus()
            return True

        return dialog, return_to_local

    def begin(self, surface):
        workspace = self.workspace
        if (workspace._closed or workspace.media_capture.busy
                or workspace.picker.state != "idle" or not isValid(surface)):
            return False
        window = surface.window()
        self._return_window = weakref.ref(window)
        focus = QApplication.focusWidget()
        self._return_focus = weakref.ref(focus) if focus is not None else None
        origin, callback = self._destination(create=False)
        if origin is None:
            # Do not construct the support UI/session inside the header click.
            # Selection must start independently of the eventual composer.
            origin = window

            def callback(ids):
                if workspace._closed:
                    return False
                _chat, return_to_chat = self._destination()
                return return_to_chat(ids) if return_to_chat is not None else False

        # Existing composers retain their caret before focus moves to selection.
        if workspace.begin(window, origin_chat=origin, return_to_origin=callback):
            return True
        return False

    def present(self, identities=()):
        origin, callback = self._destination()
        if origin is None:
            return False
        return self.workspace._deliver_references(tuple(identities), weakref.ref(origin), callback)

    def return_to_work(self):
        if self.workspace._closed:
            return
        window = _live(self._return_window)
        focus = _live(self._return_focus)
        self._return_window = None
        self._return_focus = None
        if window is not None and window.isVisible():
            window.raise_()
            window.activateWindow()
            if focus is not None and focus.isVisible() and focus.isEnabled():
                focus.setFocus()
