"""Recover at explicit presentation boundaries without hiding failed evidence."""
from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
import traceback

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout


ERROR_NOTICE_SECONDS = 3.0


class DemonstrationErrorDialog(QDialog):
    def __init__(self, title, error, parent=None):
        super().__init__(parent)
        self.setObjectName("demoErrorDialog")
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._title = title
        layout = QVBoxLayout(self)
        self.heading = QLabel(self)
        self.description = QLabel(str(error), self)
        self.continuation = QLabel(self)
        for label in (self.heading, self.description, self.continuation):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.resize(520, 180)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Ошибка демонстрации"))
        self.heading.setText(self.tr("Не удалось завершить этап «{title}».").format(title=self._title))
        self.continuation.setText(self.tr("Через 3 секунды демонстрация продолжится со следующего этапа."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


@dataclass(frozen=True)
class SceneFailure:
    scene: str
    error: str


def can_continue(execution, error):
    from llm.core.errors import LLMBudgetExceededError
    context = getattr(execution, "context", None)
    return not (execution.cancel_requested or isinstance(error, LLMBudgetExceededError)
                or getattr(context, "session_tainted", False)
                or getattr(getattr(context, "model_budget", None), "stopped", ""))


def show_scene_error(execution, key, title, error):
    """A cooperative, wall-clock three-second notice, including when hints are off."""
    if not can_continue(execution, error):
        raise error
    message = str(error) or type(error).__name__
    record = {"scene": key, "title": title, "status": "failed", "error": message,
              "exception": type(error).__name__, "details": traceback.format_exc(),
              "continued": False, "notice_seconds": ERROR_NOTICE_SECONDS}
    execution.final_evidence.setdefault("demo_scene_errors", []).append(record)
    from .demo_timing import emit_timing
    emit_timing(execution, "scene_failed", scene=key, title=title, error=message,
                exception=type(error).__name__)
    for scene in reversed(execution.final_evidence.get("demo_script_scenes", [])):
        if scene["scene"] == key:
            scene.update(status="failed", error=message)
            break
    voice = getattr(execution, "demo_narration", None)
    if voice is not None:
        voice.stop(discard_error=True)
    cursor = getattr(execution, "cursor", None)
    if cursor is not None:
        cursor.stop()
    recording = getattr(execution, "recording", None) or getattr(execution, "annotation_recording", None)
    if recording is not None and recording.current is not None:
        recording.current.update(status="failed", error=message)
    host = getattr(execution, "host", None) or getattr(execution, "selector", None)
    dialog = DemonstrationErrorDialog(title, message, host)
    try:
        dialog.show()  # Never exec/open: no modal stack or nested event loop.
        deadline = monotonic() + ERROR_NOTICE_SECONDS
        wait = getattr(execution, "wait", None) or execution._wait
        yield wait(lambda: monotonic() >= deadline, "Уведомление об ошибке демонстрации", float("inf"))
        if execution.cancel_requested:
            raise RuntimeError("Demonstration cancelled")
        record["continued"] = True
    finally:
        dialog.close()
        dialog.deleteLater()
    return SceneFailure(key, message)


def attempt_scene(execution, key, title, action, *, recover=None):
    """Only the caller knows where the next independent teaching stage begins."""
    try:
        return (yield from action())
    except Exception as error:
        if not can_continue(execution, error):
            raise
        if recover is not None:
            try:
                recover(error)
            except Exception:
                execution.context.session_tainted = True
                raise
        return (yield from show_scene_error(execution, key, title, error))


def completion_error(execution, error):
    """Keep a completed presentation with skipped steps red in the test report."""
    errors = execution.final_evidence.get("demo_scene_errors", [])
    if errors and not error and not execution.cancel_requested:
        execution.final_evidence["demonstration_completed_with_errors"] = True
        return f"Demonstration continued after {len(errors)} failed scene(s)"
    return error
