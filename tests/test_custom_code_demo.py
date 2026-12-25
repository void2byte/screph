from types import SimpleNamespace

import pytest

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout, QWidget

from application_test_lab.journeys import custom_code_demo
from screen_selector.cv.programmable.editor_dialog import CodeMethodEditorDialog


def test_runtime_preparation_selects_only_cv_and_restores_original_policy(tmp_path, monkeypatch):
    import sys
    from copy import deepcopy
    from pathlib import Path
    from application_test_lab.journeys import explorer_items_runtime, llm_services
    class Settings:
        def __init__(self):
            self.values = {"runtime_dependencies.components": {
                "cv.runtime": {"selected_source": "skip", "enabled": False},
                "script.runtime": {"selected_source": "skip", "enabled": False}}}
        def get_setting(self, key, default=None, expected_type=None):
            return self.values.get(key, default)
        def set_setting(self, key, value):
            self.values[key] = deepcopy(value)
            return True
    settings = Settings()
    from runtime.dependencies import RuntimeDependencyService
    settings.values["runtime_dependencies.components"] = RuntimeDependencyService(
        settings_manager=settings).load_policy()
    original = deepcopy(settings.values)
    restoration = []
    ex = SimpleNamespace(context=SimpleNamespace(python_executable=Path(sys.executable)),
        output=tmp_path, cancel_requested=False, final_evidence={},
        panel=SimpleNamespace(mw=SimpleNamespace(settings_manager=settings)))
    def preserve(key, replacement):
        restoration.append(lambda: settings.set_setting(key, original[key]))
        settings.set_setting(key, replacement)
    ex.preserve_setting = preserve
    monkeypatch.setattr(explorer_items_runtime, "require_disposable_settings", lambda _: settings)
    def worker(_ex, callback, **kwargs):
        yield None
        return callback()
    monkeypatch.setattr(llm_services, "worker", worker)
    for _ in custom_code_demo.prepare_code_runtime(ex):
        pass
    policy = settings.values["runtime_dependencies.components"]
    assert policy["cv.runtime"]["selected_source"] == "custom"
    assert Path(policy["cv.runtime"]["custom_path"]).resolve() == Path(sys.executable).resolve()
    assert policy["script.runtime"] == original["runtime_dependencies.components"]["script.runtime"]
    assert ex.final_evidence["cv_runtime_preflight"]["status"] == "passed"
    assert ex.final_evidence["cv_runtime_preflight"]["owned_process_stopped"]
    assert len(restoration) == 1
    restoration[0]()
    assert settings.values == original


class _EditorHost:
    def __init__(self):
        self.text = ""

    def set_text(self, text, *, clean):
        raise AssertionError("set_text would replace the CV-owned document identity")

    def current_text(self):
        return self.text


class _EditorPort(QObject):
    finished = Signal(str, object)

    def execute(self, operation, document_id, *, text):
        assert operation == "replace" and document_id == "cv-owned"
        self.last_edit = (operation, document_id, text)
        def complete():
            self.parent()._host.text = text
            self.finished.emit("fill", {"state": "completed", "operation": "replace"})
        QTimer.singleShot(0, self, complete)
        return {"operation_ref": "fill"}


class _EditorDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._host = _EditorHost()
        self._document_owner = SimpleNamespace(document_id="cv-owned", port=_EditorPort(self))
        self._message = QLabel(self)
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self._message)
        layout.addWidget(self._buttons)


class _Execution(QObject):
    def __init__(self):
        super().__init__()
        class DialogGuard:
            def __init__(self):
                self.deferred = []
                self.released = []

            def defer_dialog(self, dialog, seconds):
                self.deferred.append((dialog, seconds))

            def release_dialog(self, dialog):
                self.released.append(dialog)

        self.done = False
        self.cancel_requested = False
        self.parameters = {"speed_percent": 200}
        self.context = type("Context", (), {"dialog_guard": DialogGuard()})()
        self.host = QWidget()
        from ui_common.demo_timing import DemoTiming
        self.presentation = type(
            "Presentation",
            (),
            {"hosts": [], "host": self.host, "timing": DemoTiming.from_parameters(self.parameters),
             "set_host": lambda owner, host: (owner.hosts.append(host), setattr(owner, "host", host))},
        )()
        self.deferred = []

    def defer(self, callback, *args):
        self.deferred.append((callback, args))


def test_prepare_subject_highlight_resolves_after_canvas_release(qtbot, monkeypatch):
    def frame_source(_ex):
        yield None
    monkeypatch.setattr(custom_code_demo, "frame_source", frame_source)
    class Cursor:
        tracing = False
        trace_error = ""

        def point(self, _target, _duration, *, reduced_motion):
            assert reduced_motion is False
            return 0

        def click_pulse(self):
            pass

        def trace(self, resolve, _duration, *, on_progress, reduced_motion):
            assert reduced_motion is False
            self.highlight_target = resolve
            on_progress(1.0)

    class Presentation:
        panel_focus = None
        timing = SimpleNamespace(pointer_move=0.01, drag=0.01)

        def __init__(self):
            self.cursor = Cursor()

        def click(self, _widget):
            yield None

        def choose(self, widget, value):
            widget.setCurrentIndex(widget.findData(value))
            yield None

    selector = QWidget()
    qtbot.addWidget(selector)
    intent = QComboBox(selector)
    intent.setObjectName("ToolsPanelCreationIntentCombo")
    intent.addItem("Element", "element")
    shape = QPushButton("Rectangle", selector)
    shape.setObjectName("ToolsPanelShapeButton_rect")
    elements = {}
    gestures = []

    def release(x, y):
        gestures.append(("release", x, y))
        elements["created"] = object()

    scene = SimpleNamespace(
        press=lambda x, y: gestures.append(("press", x, y)),
        move=lambda x, y, *, held: gestures.append(("move", x, y, held)),
        release=release,
        subject=lambda kind, identity: (kind, identity),
    )

    def wait(predicate, *_args):
        assert predicate()

    presentation = Presentation()
    execution = SimpleNamespace(
        selector=selector,
        scene=scene,
        canvas=SimpleNamespace(elements_map=elements),
        presentation=presentation,
        parameters={"reduced_motion": False},
        settle=lambda _seconds: None,
        wait=wait,
    )

    flow = custom_code_demo.prepare_subject(execution, bounds=(10, 20, 110, 80))
    while True:
        try:
            next(flow)
        except StopIteration as completed:
            subject = completed.value
            break

    assert subject == ("ordinary", "created")
    assert gestures == [("press", 10, 20), ("move", 110.0, 80.0, True), ("release", 110, 80)]
    # TourCursor retains this callback for its highlight timer after release.
    midpoint = presentation.cursor.highlight_target(0.5)
    destination = presentation.cursor.highlight_target(1.0)
    assert (midpoint.x, midpoint.y) == (60, 50)
    assert (destination.x, destination.y) == (110, 80)


def test_editor_timer_remains_active_until_source_was_visible(monkeypatch, qtbot, tmp_path):
    settings = QWidget()
    qtbot.addWidget(settings)
    dialog = _EditorDialog(settings)
    qtbot.addWidget(dialog)
    execution = _Execution()
    qtbot.addWidget(execution.host)
    clock = [0.0]
    monkeypatch.setattr(custom_code_demo, "CodeMethodEditorDialog", _EditorDialog)
    dialog.show()
    monkeypatch.setattr(custom_code_demo, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        custom_code_demo.QTest,
        "mouseClick",
        lambda widget, *_args, **_kwargs: widget.click(),
    )

    timer, outcome = custom_code_demo._editor_timer(
        execution,
        settings,
        tmp_path / "editor.png",
    )
    timer.setInterval(60_000)  # Ticks are emitted explicitly; only editor acknowledgements are asynchronous.
    timer.start()
    timer.timeout.emit()
    qtbot.waitUntil(lambda: outcome["filled"])

    assert timer.isActive()
    assert dialog._host.current_text() == custom_code_demo.CODE_SOURCE
    assert execution.host is dialog
    assert execution.context.dialog_guard.deferred == [(dialog, 15.0)]
    assert execution.context.dialog_guard.released == []

    timer.timeout.emit()
    assert timer.isActive()
    assert outcome["ready_at"] == 0
    clock[0] = execution.presentation.timing.feedback
    timer.timeout.emit()
    assert outcome["ready_at"] == clock[0] + 1.5
    assert (tmp_path / "editor-ready.png").is_file()

    clock[0] = outcome["ready_at"] - .01
    timer.timeout.emit()
    assert timer.isActive()

    clock[0] = outcome["ready_at"]
    timer.timeout.emit()
    assert not timer.isActive()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert (tmp_path / "editor.png").is_file()
    assert execution.context.dialog_guard.released == [dialog]


def test_modeless_finish_reparents_presentation_before_owner_deletion(monkeypatch, qtbot, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from shiboken6 import isValid
    settings = QWidget()
    dialog = _EditorDialog(settings)
    # Same lifecycle as ProgrammableOperationSettingsWidget._open_editor.
    dialog.finished.connect(lambda _result: dialog.deleteLater())
    qtbot.addWidget(settings)
    execution = _Execution()
    return_host = execution.host
    qtbot.addWidget(return_host)
    overlay = QWidget(return_host)
    cursor_timer = QTimer(overlay)
    def set_host(host):
        execution.presentation.host = host
        overlay.setParent(host)
    execution.presentation.set_host = set_host
    dialog.show()
    monkeypatch.setattr(custom_code_demo, "CodeMethodEditorDialog", _EditorDialog)
    timer, outcome = custom_code_demo._editor_timer(execution, settings, tmp_path / "editor.png")
    timer.setInterval(60_000)  # Ticks are emitted explicitly; only editor acknowledgements are asynchronous.
    timer.start()
    timer.timeout.emit()
    assert overlay.parent() is dialog
    dialog.done(int(QDialog.DialogCode.Accepted))
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(dialog)
    assert outcome["finished"] and not outcome["error"]
    assert execution.host is return_host
    assert overlay.parent() is return_host and isValid(cursor_timer)


def test_owned_document_edit_rejection_finishes_without_waiting_for_watchdog(monkeypatch, qtbot, tmp_path):
    settings = QWidget()
    dialog = _EditorDialog(settings)
    qtbot.addWidget(settings)
    qtbot.addWidget(dialog)
    execution = _Execution()
    return_host = execution.host
    qtbot.addWidget(return_host)
    dialog.show()
    monkeypatch.setattr(custom_code_demo, "CodeMethodEditorDialog", _EditorDialog)
    port = dialog._document_owner.port
    def reject_edit(operation, document_id, *, text):
        assert (operation, document_id, text) == ("replace", "cv-owned", custom_code_demo.CODE_SOURCE)
        QTimer.singleShot(0, port, lambda: port.finished.emit(
            "fill", {"state": "failed", "error_code": "editor.stale_revision"}))
        return {"operation_ref": "fill"}
    monkeypatch.setattr(port, "execute", reject_edit)
    timer, outcome = custom_code_demo._editor_timer(execution, settings, tmp_path / "editor.png")
    timer.start()
    timer.timeout.emit()
    qtbot.waitUntil(lambda: outcome["finished"])
    assert outcome["error"] == "Code source publication failed: editor.stale_revision"
    assert not outcome["filled"] and not timer.isActive()
    assert dialog._document_owner.document_id == "cv-owned"
    assert execution.host is return_host


def test_editor_timer_waits_for_monaco_frontend_before_setting_source(
    monkeypatch, qtbot, tmp_path
):
    settings = QWidget()
    qtbot.addWidget(settings)
    dialog = _EditorDialog(settings)
    dialog._host.bridge = SimpleNamespace(
        is_ready=False,
        applied_configuration=None,
    )
    qtbot.addWidget(dialog)
    execution = _Execution()
    qtbot.addWidget(execution.host)
    clock = [0.0]
    monkeypatch.setattr(custom_code_demo, "CodeMethodEditorDialog", _EditorDialog)
    dialog.show()
    monkeypatch.setattr(custom_code_demo, "monotonic", lambda: clock[0])

    timer, outcome = custom_code_demo._editor_timer(
        execution,
        settings,
        tmp_path / "editor.png",
    )
    timer.setInterval(60_000)  # Ticks are emitted explicitly; only editor acknowledgements are asynchronous.
    timer.start()
    timer.timeout.emit()

    assert timer.isActive()
    assert dialog._host.current_text() == ""
    assert outcome["filled"] is False

    dialog._host.bridge.is_ready = True
    dialog._host.bridge.applied_configuration = {"theme": "dark"}
    timer.timeout.emit()
    qtbot.waitUntil(lambda: outcome["filled"])

    assert dialog._host.current_text() == custom_code_demo.CODE_SOURCE
    assert outcome["filled"] is True
    assert outcome["ready_at"] == 0.0
    timer.stop()


def test_code_method_dialog_adds_monaco_surface_instead_of_wrapper(monkeypatch, qtbot):
    class EditorWrapper:
        def __init__(self, parent):
            self.surface = QWidget(parent)

        def widget(self):
            return self.surface

    class Host:
        def __init__(self, document_store):
            self.document_store = document_store
            self.initialized = False

        def initialize(self):
            self.initialized = True

        def current_text(self):
            return self.document_store.snapshot().current_text

        def close_language_services(self):
            return None

    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.create_editor_host",
        lambda *, editor, document_store: Host(document_store),
    )
    wrapper = EditorWrapper(None)

    dialog = CodeMethodEditorDialog(
        "def process(inputs):\n    return {'text': 'ok'}\n",
        editor_factory=lambda parent: wrapper,
    )
    qtbot.addWidget(dialog)

    assert dialog._editor is wrapper
    assert dialog._editor_widget is wrapper.surface
    assert dialog.layout().indexOf(wrapper.surface) >= 0
    host = dialog._host
    assert host.initialized
    assert host.current_text() == "def process(inputs):\n    return {'text': 'ok'}\n"


@pytest.mark.parametrize("outcome_kind", ["complete", "error", "cancel", "timeout"])
def test_editor_explanation_starts_on_source_and_waits_for_voice(monkeypatch, qtbot, tmp_path, outcome_kind):
    settings = QWidget()
    qtbot.addWidget(settings)
    dialog = _EditorDialog(settings)
    qtbot.addWidget(dialog)
    ex = _Execution()
    qtbot.addWidget(ex.host)
    ex.parameters["narration_enabled"] = True
    clock, started = [0.0], []
    ex.clock = SimpleNamespace(paused=False, elapsed=lambda: clock[0])
    voice = ex.demo_narration = SimpleNamespace(busy=True, error="")
    monkeypatch.setattr(custom_code_demo, "CodeMethodEditorDialog", _EditorDialog)
    dialog.show()
    monkeypatch.setattr(custom_code_demo, "monotonic", lambda: clock[0])
    monkeypatch.setattr(custom_code_demo.QTest, "mouseClick", lambda button, *a, **k: button.click())
    def on_ready():
        assert ex.host is dialog and dialog._host.current_text() == custom_code_demo.CODE_SOURCE
        assert (tmp_path / "editor-ready.png").is_file()
        started.append("voice-on-visible-source")
    timer, outcome = custom_code_demo._editor_timer(ex, settings, tmp_path / "editor.png", on_ready=on_ready)
    timer.setInterval(60_000)  # Ticks are emitted explicitly; only editor acknowledgements are asynchronous.
    timer.start()
    timer.timeout.emit()
    qtbot.waitUntil(lambda: outcome["filled"])
    assert not started  # The host has accepted text; its displayed copy is checked next.
    timer.timeout.emit()
    assert not started  # Native model acknowledgement still precedes render settling.
    clock[0] = ex.presentation.timing.feedback
    timer.timeout.emit()
    assert started == ["voice-on-visible-source"]
    assert outcome["error"] == ""
    clock[0] = 20
    timer.timeout.emit()
    assert timer.isActive() and dialog.result() != QDialog.DialogCode.Accepted
    assert ex.context.dialog_guard.deferred == [(dialog, 180.0)]
    if outcome_kind == "complete":
        voice.busy, ex.clock.paused = False, True
        timer.timeout.emit()
        assert timer.isActive()
        ex.clock.paused = False
    elif outcome_kind == "error":
        voice.error = "audio failed"
    elif outcome_kind == "cancel":
        ex.cancel_requested = True
    else:
        clock[0] = 181
    timer.timeout.emit()
    assert not timer.isActive()
    assert (dialog.result() == QDialog.DialogCode.Accepted) == (outcome_kind == "complete")
    assert (tmp_path / "editor.png").exists() == (outcome_kind == "complete")
    assert len(started) == 1
    assert ex.context.dialog_guard.released == [dialog]


def test_modeless_editor_waits_for_async_accept_and_ignores_unrelated_editor(monkeypatch, qtbot, tmp_path):
    class DelayedEditor(_EditorDialog):
        def accept(self):
            self.accept_calls = getattr(self, "accept_calls", 0) + 1

    settings, unrelated_settings = QWidget(), QWidget()
    dialog, unrelated = DelayedEditor(settings), DelayedEditor(unrelated_settings)
    for widget in (settings, unrelated_settings, dialog, unrelated):
        qtbot.addWidget(widget)
    dialog.show()
    unrelated.show()
    execution = _Execution()
    qtbot.addWidget(execution.host)
    clock = [0.0]
    monkeypatch.setattr(custom_code_demo, "CodeMethodEditorDialog", DelayedEditor)
    monkeypatch.setattr(custom_code_demo, "monotonic", lambda: clock[0])
    timer, outcome = custom_code_demo._editor_timer(execution, settings, tmp_path / "editor.png")
    timer.setInterval(60_000)  # Ticks are emitted explicitly; only editor acknowledgements are asynchronous.
    timer.start()
    timer.timeout.emit()
    qtbot.waitUntil(lambda: outcome["filled"])
    timer.timeout.emit()
    clock[0] = execution.presentation.timing.feedback
    timer.timeout.emit()
    assert outcome["ready_at"] == clock[0] + 1.5
    clock[0] = outcome["ready_at"]
    timer.timeout.emit()
    assert dialog.accept_calls == 1
    assert unrelated._host.current_text() == ""
    assert timer.isActive() and not outcome["finished"]
    timer.timeout.emit()
    assert dialog.accept_calls == 1
    dialog.done(int(QDialog.DialogCode.Accepted))
    assert outcome["finished"] and not outcome["error"]
    assert not timer.isActive()
    assert execution.context.dialog_guard.released == [dialog]
