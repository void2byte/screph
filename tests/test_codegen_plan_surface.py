from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QTextEdit, QWidget

from ide_interaction.codegen.gui.agent_activity_controller import AgentActivityController


_APP = QApplication.instance() or QApplication([])


class _DummyAgentPlanWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.plan_list = QListWidget(self)
        self.plan_preview = QTextEdit(self)
        self.plan_summary_label = QLabel(self)
        self.tasks_list = QListWidget(self)
        self.task_preview = QTextEdit(self)
        self.tasks_summary_label = QLabel(self)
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


def test_agent_plan_surface_shows_empty_state_by_default():
    widget = _DummyAgentPlanWidget()
    widget.controller.initialize()

    assert widget.plan_list.count() == 0
    assert widget.plan_preview.toPlainText() == ""
    assert widget.plan_summary_label.text() == "Пока нет плана."

    widget.deleteLater()
    _APP.processEvents()


def test_agent_plan_surface_extracts_numbered_plan_from_response():
    widget = _DummyAgentPlanWidget()
    widget.controller.initialize()

    widget.controller.replace_plan_from_response(
        """
        План:
        1. Inspect auth flow
        2. Patch login.py
        3. Run smoke test
        """,
        reveal=True,
    )

    assert widget.last_revealed_tab == "plan"
    assert widget.plan_list.count() == 3
    assert widget.plan_list.item(0).text() == "1. Inspect auth flow"
    preview_text = widget.plan_preview.toPlainText()
    assert "Inspect auth flow" in preview_text
    assert "1. Inspect auth flow" in preview_text
    assert widget.plan_summary_label.text() == "Пунктов плана: 3 | из ответа"
    assert widget.saved_state_calls == 1

    widget.deleteLater()
    _APP.processEvents()


def test_agent_plan_surface_falls_back_to_execution_outline():
    widget = _DummyAgentPlanWidget()
    widget.controller.initialize()

    widget.controller.replace_plan_from_response(
        "Done.",
        steps=[
            {"kind": "action", "tool_name": "screph_search", "summary": "Find auth usage"},
            {"kind": "action", "tool_name": "screph_file", "summary": "Patch login.py"},
        ],
    )

    assert widget.plan_list.count() == 2
    assert widget.plan_list.item(0).text() == "1. Find auth usage"
    assert "Find auth usage" in widget.plan_preview.toPlainText()
    assert widget.plan_summary_label.text() == "Пунктов плана: 2 | из шагов выполнения"

    widget.deleteLater()
    _APP.processEvents()


def test_agent_plan_surface_restores_snapshot_without_persisting_again():
    source = _DummyAgentPlanWidget()
    source.controller.initialize()
    source.controller.replace_plan(
        [{"text": "Inspect"}, {"text": "Patch", "done": True}],
        raw_text="1. Inspect\n2. Patch",
        source="response",
    )

    restored = _DummyAgentPlanWidget()
    restored.controller.initialize()
    restored.controller.restore(
        agent_plan=source.controller.plan_snapshot(),
        agent_steps=(),
    )

    assert restored.plan_list.count() == 2
    assert restored.plan_preview.toPlainText() == "Inspect\n\n1. Inspect\n2. Patch"
    assert restored.controller.plan_snapshot() == source.controller.plan_snapshot()
    assert restored.saved_state_calls == 0

    source.deleteLater()
    restored.deleteLater()
    _APP.processEvents()
