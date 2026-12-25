from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QTextEdit, QWidget

from ide_interaction.codegen.gui.agent_activity_controller import AgentActivityController


_APP = QApplication.instance() or QApplication([])


class _DummyAgentStepsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.tasks_list = QListWidget(self)
        self.task_preview = QTextEdit(self)
        self.tasks_summary_label = QLabel(self)
        self.plan_list = QListWidget(self)
        self.plan_preview = QTextEdit(self)
        self.plan_summary_label = QLabel(self)
        self.saved_state_calls = 0
        self.last_revealed_tab = ""
        self.controller = AgentActivityController(
            plan_list=self.plan_list,
            plan_preview=self.plan_preview,
            plan_summary_label=self.plan_summary_label,
            tasks_list=self.tasks_list,
            task_preview=self.task_preview,
            tasks_summary_label=self.tasks_summary_label,
            translate=lambda text: text,
            save_state=self._save_project_state,
            show_plan_tab=lambda: setattr(self, "last_revealed_tab", "plan"),
            show_tasks_tab=lambda: setattr(self, "last_revealed_tab", "tasks"),
        )

    def _save_project_state(self) -> None:
        self.saved_state_calls += 1


def test_agent_steps_surface_shows_default_empty_state():
    widget = _DummyAgentStepsWidget()
    widget.controller.initialize()

    assert widget.tasks_list.count() == 0
    assert widget.task_preview.toPlainText() == ""
    assert widget.tasks_summary_label.text() == "Пока нет шагов плана."

    widget.deleteLater()
    _APP.processEvents()


def test_agent_steps_surface_formats_and_selects_steps():
    widget = _DummyAgentStepsWidget()
    widget.controller.initialize()

    widget.controller.replace_steps(
        [
            {
                "kind": "action",
                "tool_name": "screph_search",
                "summary": "Find auth usage",
                "status": "done",
            },
            {
                "kind": "task",
                "tool_name": "task_tracker",
                "summary": "Patch login.py",
                "status": "in_progress",
                "notes": "main.py",
                "source": "task_tracker",
            },
        ],
        reveal=True,
    )

    assert widget.last_revealed_tab == "tasks"
    assert widget.tasks_list.count() == 2
    assert widget.tasks_list.item(0).text() == "1. Find auth usage [action | done]"
    assert widget.tasks_list.item(1).text() == "2. Patch login.py [task | in_progress]"
    preview_text = widget.task_preview.toPlainText()
    assert "Шаг 1" in preview_text
    assert "Инструмент: screph_search" in preview_text
    assert "Сводка: Find auth usage" in preview_text
    assert "Статус: done" in preview_text
    widget.tasks_list.setCurrentRow(1)
    preview_text = widget.task_preview.toPlainText()
    assert "Заметки: main.py" in preview_text
    assert "Источник: task_tracker" in preview_text
    assert widget.tasks_summary_label.text() == "Шагов плана: 2 | in_progress=1 | done=1"
    assert widget.saved_state_calls == 1

    widget.deleteLater()
    _APP.processEvents()


def test_agent_steps_surface_restores_snapshot_without_persisting_again():
    source = _DummyAgentStepsWidget()
    source.controller.initialize()
    source.controller.replace_steps(
        [{"kind": "action", "summary": "Inspect", "status": "done"}]
    )

    restored = _DummyAgentStepsWidget()
    restored.controller.initialize()
    restored.controller.restore(
        agent_plan=None,
        agent_steps=source.controller.steps_snapshot(),
    )

    assert restored.tasks_list.count() == 1
    assert "Сводка: Inspect" in restored.task_preview.toPlainText()
    assert restored.controller.steps_snapshot() == source.controller.steps_snapshot()
    assert restored.saved_state_calls == 0

    source.deleteLater()
    restored.deleteLater()
    _APP.processEvents()
