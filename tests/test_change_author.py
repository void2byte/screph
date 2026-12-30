"""Whose change it is: in the history of the project and in its menu."""

import pytest
from PySide6.QtWidgets import QToolButton, QWidget

from screen_selector.selector.application.change_author import (
    PERSON, PROGRAM, AuthorKind, ChangeAuthor, author_of_run, changing_as, current_author)
from screen_selector.selector.application.undo.history_adapters import QUndoStackHistoryAdapter
from screen_selector.selector.application.undo.history_contracts import HistoryKey, HistoryScope, HistoryText
from screen_selector.selector.application.undo.project_command import CommandMetadata, ProjectCommand, SubjectRef
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.application.undo.undo_context_registry import UndoContextRegistry
from screen_selector.selector.application.undo.undo_router import UndoRouter
from screen_selector.selector.ui.history.history_navigator_widget import HistoryNavigatorWidget

CLAUDE = ChangeAuthor(AuthorKind.AGENT, "Claude Code")


class Change(ProjectCommand):
    def __init__(self, label, *subjects):
        super().__init__(CommandMetadata(label=label, project_generation=1, affected_subjects=tuple(
            SubjectRef("element", subject) for subject in subjects)))

    def _prepare_transition(self, direction):
        return direction

    def _apply_prepared_transition(self, direction, prepared_payload):
        pass


@pytest.fixture
def service(qapp):
    return ProjectUndoService(project_generation=1)


def authors(service):
    return [entry.authors for entry in service.entries()]


def test_the_service_stamps_whoever_works_now(service):
    service.execute(Change("By hand"))
    with changing_as(CLAUDE) as work:
        service.execute(Change("By an agent", "1", "2"))
        with changing_as(PROGRAM):  # a calculation inside does not become the work of the agent
            service.execute(Change("By itself", "7"))
        service.execute(Change("Again", "2", "3"))
    assert current_author() is PERSON
    assert authors(service) == [(), (PERSON,), (CLAUDE,), (PROGRAM,), (CLAUDE,)]
    assert [subject.subject_id for subject in work.subjects] == ["1", "2", "3"]


def test_a_group_belongs_to_everybody_who_has_worked_in_it(service):
    with service.transaction("Together"):
        service.execute(Change("By hand"))
        with changing_as(CLAUDE):
            service.execute(Change("One"))
            service.execute(Change("Two"))
    assert authors(service) == [(), (PERSON, CLAUDE)]


def test_a_later_result_belongs_to_whoever_has_begun_the_calculation():
    assert author_of_run("user") is PERSON and author_of_run("automatic") is PROGRAM
    assert author_of_run("agent") == ChangeAuthor(AuthorKind.AGENT)
    with changing_as(CLAUDE):
        assert author_of_run("user") is CLAUDE


@pytest.fixture
def navigator(service, qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    adapter = QUndoStackHistoryAdapter(
        service.stack, key=HistoryKey(owner_kind="test", owner_instance_id="project",
                                      project_generation=0, scope=HistoryScope.PROJECT),
        context_label=HistoryText.translated("HistoryContext", "Проект"))
    registry = UndoContextRegistry(project_generation=0)
    registry.register(adapter, root_widget=window)
    yield HistoryNavigatorWidget(registry, UndoRouter(registry, action_parent=window), parent=window)


def rows(navigator):
    return [action.text().split("  ")[-1] for action in navigator.history_menu.actions()
            if action.isVisible() and action.isCheckable()]


def test_the_menu_names_the_authors_and_shows_the_changes_of_one(service, navigator):
    service.execute(Change("Рамка"))
    navigator._rebuild_menu()
    assert rows(navigator)[0] == "Рамка"  # nobody else has worked here: no names, no choice
    assert not navigator.history_menu.findChildren(QToolButton, "selectorHistoryAuthor")
    with changing_as(CLAUDE):
        service.execute(Change("Границы"))
    navigator._rebuild_menu()
    assert rows(navigator)[:2] == ["Границы · Claude Code", "Рамка · вы"]
    assert navigator._registry.active_adapter.previous_label() == "Границы (Claude Code)"
    chosen = {button.text(): button for button in navigator.history_menu.findChildren(
        QToolButton, "selectorHistoryAuthor")}
    assert list(chosen) == ["Все", "Вы", "Claude Code"]
    chosen["Claude Code"].click()
    assert rows(navigator) == ["Границы · Claude Code"]
    chosen["Все"].click()
    assert len(rows(navigator)) == 3
