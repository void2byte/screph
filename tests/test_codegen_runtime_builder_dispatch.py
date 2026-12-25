import pytest
from PySide6.QtWidgets import QLabel, QTextEdit, QWidget

from ide_interaction.codegen.gui.runtime_diagnostics_controller import (
    CodegenRuntimeDiagnosticsController,
    RuntimeDiagnosticsPorts,
)
from ide_interaction.codegen.gui.runtime_execution_controller import (
    CodegenRuntimeExecutionController,
    RuntimeExecutionPorts,
    RuntimeExecutionView,
)


pytestmark = pytest.mark.usefixtures("qapp")


class _DummyRuntimeExecutionWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.chat_input = QTextEdit(self)
        self.builder_tab_shown = 0
        self.chat_events = []
        self.send_calls = 0

    def _show_builder_tab(self) -> None:
        self.builder_tab_shown += 1

    def _append_chat(self, role: str, text: str, **_kwargs) -> None:
        self.chat_events.append((role, text))

    def _send_chat_message(self) -> None:
        self.send_calls += 1

    def _set_chat_input_message(self, message: str, **_kwargs) -> None:
        self.chat_input.setPlainText(message)


class _DummyRuntimeFixWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.chat_input = QTextEdit(self)
        self.chat_events = []
        self._materials = {}
        self.attachments = []
        self.chat_attachment_controller = type(
            "Attachments",
            (),
            {"add_paths": lambda controller, paths: self.attachments.extend(paths)},
        )()
        self.send_calls = 0

    def _set_chat_input_message(self, message: str, *, only_if_empty: bool = False) -> None:
        if only_if_empty and self.chat_input.toPlainText().strip():
            return
        self.chat_input.setPlainText(message)

    def _add_material(self, **kwargs):
        material_id = "m1"
        self._materials[material_id] = dict(kwargs)
        return material_id

    def _append_chat(self, role: str, text: str, **_kwargs) -> None:
        self.chat_events.append((role, text))

    def _send_chat_message(self) -> None:
        self.send_calls += 1


class _RuntimeManager:
    def should_use_runtime_fix_context(self):
        return True

    def runtime_fix_policy(self):
        return "auto"

    def should_attach_runtime_fix_files(self):
        return False

    def collect_active_debug_context(self, *, max_log_chars):
        return {
            "runner_id": "python_runner",
            "display_name": "Python",
            "state": "error",
            "log_tail": "traceback",
        }

    def load_diagnostics_bundle(self, _path):
        return {}

    def should_auto_export_diagnostics(self, _summary):
        return False


def _diagnostics_controller(widget, *, manager=None):
    return CodegenRuntimeDiagnosticsController(
        parent=widget,
        manager=manager or _RuntimeManager(),
        summary_label=QLabel(widget),
        translate=lambda text: text,
        ports=RuntimeDiagnosticsPorts(
            set_chat_input=widget._set_chat_input_message,
            show_builder=lambda: None,
            add_material=widget._add_material,
            material_title=lambda material_id: str(
                widget._materials.get(material_id, {}).get("title") or material_id
            ),
            append_chat=widget._append_chat,
            send_chat=widget._send_chat_message,
            add_attachments=widget.chat_attachment_controller.add_paths,
            attachment_path_key=lambda path: str(path).lower(),
            set_status=lambda *_args, **_kwargs: None,
        ),
    )


def test_preflight_fix_preview_dispatches_into_builder_chat():
    widget = _DummyRuntimeExecutionWidget()
    controller = CodegenRuntimeExecutionController(
        parent=widget,
        manager=object(),
        translate=lambda text: text,
        view=RuntimeExecutionView(),
        ports=RuntimeExecutionPorts(
            get_current_file=lambda: None,
            set_current_file=lambda _path: None,
            get_explorer_file=lambda: None,
            persist_editor=lambda _path, done: done(True),
            cancel_preparation=lambda: None,
            set_current_file_display=lambda *_args, **_kwargs: None,
            set_status=lambda *_args, **_kwargs: None,
            set_chat_input=widget._set_chat_input_message,
            show_builder=widget._show_builder_tab,
            append_chat=widget._append_chat,
            send_chat=widget._send_chat_message,
            set_summary=lambda _summary: None,
            show_execution=lambda: None,
            has_runtime_summary=lambda: False,
        ),
    )

    controller.start_preflight_fix(
        {
            "errors": ["broken syntax"],
            "suggestions": ["repair the script"],
            "script_path": "main.py",
            "script_preview": "bad()",
        }
    )

    assert widget.builder_tab_shown == 1
    assert widget.send_calls == 1
    assert "перед запуском" in widget.chat_events[0][1].lower()
    assert "broken syntax" in widget.chat_input.toPlainText()


def test_runtime_fix_preview_dispatches_into_builder_chat():
    widget = _DummyRuntimeFixWidget()
    controller = _diagnostics_controller(widget)

    controller.start_fix_preview()

    assert widget.send_calls == 1
    assert "Исправь текущий код" in widget.chat_input.toPlainText()
    assert any(
        role == "runtime" and "диагностику запуска" in text
        for role, text in widget.chat_events
    )


def test_runtime_summary_uses_user_facing_labels():
    widget = _DummyRuntimeFixWidget()
    controller = _diagnostics_controller(widget)

    controller.set_summary(
        {
            "state": "running",
            "current_step": "run tests",
            "error_count": 2,
            "duration_s": 1.25,
            "metrics": {"files": 3},
        }
    )

    text = controller._summary_label.text()
    assert "Состояние: running" in text
    assert "Длительность: 1.2 с" in text
    assert "Шаг: run tests" in text
    assert "Ошибки: 2" in text
    assert "Метрики: files=3" in text
