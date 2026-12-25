from types import SimpleNamespace

from PySide6.QtWidgets import QTextEdit, QWidget

from ide_interaction.codegen.gui.chat_voice_controller import ChatVoiceController


class _Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)


class _Handle:
    def __init__(self, calls):
        self.session_id = "voice-1"
        self.state = SimpleNamespace(is_terminal=False)
        self._calls = calls

    def finish_input(self):
        self._calls.append("finish")

    def cancel(self):
        self._calls.append("cancel")


class _VoiceWidget:
    def __init__(self, calls, **kwargs):
        self.calls = calls
        self.kwargs = kwargs
        self.voice_session_started = _Signal()
        self.voice_session_terminal = _Signal()
        self.destroyed = _Signal()
        self.handle = _Handle(calls)
        self.visible = False

    def open_as_window(self, *, stay_on_top):
        self.calls.append(("open", stay_on_top))
        self.visible = True

    def setAttribute(self, *args):
        self.calls.append("attribute")

    def start_voice_session(self, *, consumer_request_id):
        self.calls.append(("start", consumer_request_id.startswith("codegen:")))
        return self.handle

    def isVisible(self):
        return self.visible

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def raise_(self):
        self.calls.append("raise")

    def activateWindow(self):
        self.calls.append("activate")

    def reset_voice_session_ui(self, *, hide_widget):
        self.calls.append(("reset", hide_widget))

    def close(self):
        self.calls.append("close")

    def deleteLater(self):
        self.calls.append("deleteLater")


def test_chat_voice_controller_owns_session_and_widget_shutdown(qapp):
    parent = QWidget()
    chat_input = QTextEdit(parent)
    calls = []
    created = []

    def factory(**kwargs):
        widget = _VoiceWidget(calls, **kwargs)
        created.append(widget)
        return widget

    controller = ChatVoiceController(
        parent=parent,
        settings_manager=object(),
        session_runtime=object(),
        chat_input=chat_input,
        translate=lambda text: text,
        set_status=lambda text, **kwargs: calls.append(("status", text, kwargs)),
        widget_factory=factory,
    )

    controller.start()
    controller.start()
    controller.close()

    assert len(created) == 1
    assert ("start", True) in calls
    assert "finish" in calls
    assert "cancel" in calls
    assert "close" in calls
    assert "deleteLater" in calls

    parent.deleteLater()
    qapp.processEvents()


def test_chat_voice_controller_reports_missing_runtime(qapp):
    parent = QWidget()
    statuses = []
    controller = ChatVoiceController(
        parent=parent,
        settings_manager=object(),
        session_runtime=None,
        chat_input=QTextEdit(parent),
        translate=lambda text: text,
        set_status=lambda text, **kwargs: statuses.append((text, kwargs)),
    )

    controller.start()

    assert statuses[-1] == ("Голосовой runtime не был подключён", {"color": "red"})

    parent.deleteLater()
    qapp.processEvents()
