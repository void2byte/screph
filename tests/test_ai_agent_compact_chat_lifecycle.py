"""Qt virtual callbacks remain harmless after Python wrapper state is gone."""

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QWidget
from types import SimpleNamespace

from ai_agent.ui.compact_chat_controller import AgentCompactChatController
from ai_agent.ui.task_job_wait import AgentTaskJobWait


def test_stateless_native_filter_passes_language_change_to_widget(qtbot):
    changes = []

    class WatchedWidget(QWidget):
        def changeEvent(self, event):
            if event.type() == QEvent.Type.LanguageChange:
                changes.append(event.type())
            super().changeEvent(event)

    watched = WatchedWidget()
    qtbot.addWidget(watched)
    watched._delegated_execution = SimpleNamespace(waiter=AgentTaskJobWait(watched))
    controller = AgentCompactChatController(watched)
    # During cyclic GC, native QObject callbacks can outlive their Python
    # instance dictionary. Keep all owned objects alive and restore the state
    # before teardown, making this callback boundary deterministic.
    state = vars(controller).copy()
    vars(controller).clear()
    try:
        QCoreApplication.sendEvent(watched, QEvent(QEvent.Type.LanguageChange))
        assert changes == [QEvent.Type.LanguageChange]
    finally:
        vars(controller).update(state)
        watched.removeEventFilter(controller)
