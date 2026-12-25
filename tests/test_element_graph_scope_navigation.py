from dataclasses import replace

from PySide6.QtCore import QCoreApplication, Qt, QTranslator
from PySide6.QtGui import QFontDatabase

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.project_io.graph_view import ProjectGraphView
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget
from tests.test_element_graph_branch_layout import _tree


def test_scope_actions_open_nested_and_other_branches_without_mutating_selection(qtbot, monkeypatch):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    widget.resize(320, 360)
    widget.show()
    elements = {key: ScreenElement(id=key, name=key, parent_id=parent,
                                  x1=0, y1=0, x2=10, y2=10)
                for key, parent in (("root", None), ("login", "root"),
                                    ("form", "login"), ("other", "root"))}
    widget.update_graph(elements, "login")
    qtbot.waitUntil(lambda: not widget._graph_dirty)
    graph = widget.graph_view._graph
    effects = []
    widget.element_selected.connect(lambda *args: effects.append(args))
    widget.element_visibility_toggled.connect(lambda *args: effects.append(args))
    assert widget.scope_label.text() == "Весь граф проекта · все кадры"
    assert widget.graph_view.show_all
    qtbot.mouseClick(widget.full_graph_button, Qt.MouseButton.LeftButton)
    assert widget.scope_label.text() == "Все объекты · размеченные кадры"
    assert not widget.back_button.isEnabled()
    qtbot.mouseClick(widget.branch_button, Qt.MouseButton.LeftButton)
    assert widget.scope_label.text() == "Ветка: login"
    widget.select_element("form")
    assert widget.graph_view.branch_root_id == "login"
    qtbot.mouseClick(widget.branch_button, Qt.MouseButton.LeftButton)
    assert widget.scope_label.text() == "Ветка: form"
    widget.select_element("other")
    assert widget.graph_view.branch_root_id == "form"
    qtbot.mouseClick(widget.branch_button, Qt.MouseButton.LeftButton)
    assert widget.scope_label.text() == "Ветка: other"
    for expected in ("form", "login", None):
        qtbot.mouseClick(widget.back_button, Qt.MouseButton.LeftButton)
        assert widget.graph_view.branch_root_id == expected
        assert widget.graph_view._selected_node_id == "other"
    assert not widget.back_button.isEnabled()
    qtbot.mouseClick(widget.branch_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(widget.full_graph_button, Qt.MouseButton.LeftButton)
    assert widget.scope_label.text() == "Весь граф проекта · все кадры"
    assert widget.full_graph_button.isChecked()
    assert widget.graph_view.remembered_branch_root_id == "other"
    assert widget.back_button.isEnabled()
    qtbot.mouseClick(widget.full_graph_button, Qt.MouseButton.LeftButton)
    assert widget.graph_view.branch_root_id == "other"
    assert not widget.full_graph_button.isChecked()
    widget.graph_view.set_show_all(True)  # The timeline uses the same owner port.
    assert widget.full_graph_button.isChecked()
    qtbot.mouseClick(widget.back_button, Qt.MouseButton.LeftButton)
    assert not widget.graph_view.show_all
    assert widget.graph_view.branch_root_id is None
    assert not widget.full_graph_button.isChecked()
    assert widget.graph_view._selected_node_id == "other"
    assert widget.graph_view._graph is graph
    assert effects == []


def test_scope_history_rejects_missing_targets_and_prunes_deleted_roots(qtbot, monkeypatch):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    view = ProjectGraphView(compact_nodes=True)
    qtbot.addWidget(view)
    graph = _tree()
    view.set_graph(graph)
    view.select_node("b1")
    for root in ("a", "a1", "b"):
        assert view.set_branch_root(root)
    assert not view.set_branch_root("missing")
    # An older scope can disappear without invalidating the current branch.
    view.set_graph(replace(graph, nodes=tuple(n for n in graph.nodes if n.node_id != "a1")))
    assert view.go_back()
    assert view.branch_root_id == "a"
    assert view._selected_node_id == "b1"
    # Deleting the active root resets navigation rather than leaving a stale Back.
    view.set_graph(replace(graph, nodes=tuple(n for n in graph.nodes if n.node_id != "a")))
    assert view.branch_root_id is None
    assert not view.can_go_back
    assert not view.go_back()
    view.set_branch_root("b")
    view.set_graph(None)
    assert view.branch_root_id is None and not view.can_go_back


def test_full_scope_toggle_preserves_branch_history_and_publishes_coherent_state(qtbot, monkeypatch):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    view = ProjectGraphView(compact_nodes=True)
    qtbot.addWidget(view)
    graph = _tree()
    view.set_graph(graph)
    scopes, branches = [], []
    view.scope_changed.connect(lambda: scopes.append(
        (view.show_all, view.remembered_branch_root_id, view.branch_root_id)))
    view.branch_changed.connect(branches.append)
    # Full/scoped whole markup are distinct even before a branch is selected.
    assert view.show_all
    view.set_branch_root("a")
    assert view.go_back() and view.show_all  # Back to the whole project it was opened from.
    scopes.clear(), branches.clear()
    view.set_show_all(False)
    assert scopes == [(False, None, None)]
    assert branches == []
    view.select_node("a1")
    view.set_branch_root("a")
    view.set_branch_root("a1")
    for _ in range(3):
        view.set_branch_root(None)
        assert scopes[-1] == (True, "a1", None)
        assert view.can_go_back
        view.set_show_all(False)
        assert scopes[-1] == (False, "a1", "a1")
    assert view.go_back() and view.branch_root_id == "a"
    assert view._selected_node_id == "a1"
    assert view._graph is graph
    view.set_show_all(True)
    branch_events = list(branches)
    view.set_graph(replace(graph, nodes=tuple(n for n in graph.nodes if n.node_id != "a")))
    assert scopes[-1] == (True, None, None)
    assert branches == branch_events  # Effective full projection did not change.
    assert not view.can_go_back
    view.set_show_all(False)
    assert scopes[-1] == (False, None, None)
    view.set_branch_root("b")
    view.set_show_all(True)
    view.set_graph(None)
    assert scopes[-1] == (True, None, None)
    assert view.show_all and not view.can_go_back
    view.reset_scope()
    assert scopes[-1] == (True, None, None)
    assert view.show_all and view.remembered_branch_root_id is None


def test_scope_name_stays_bounded_and_retranslates_without_losing_navigation(qtbot, monkeypatch):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/segoeui.ttf")
    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    widget.resize(320, 360)
    widget.show()
    name = "Вход в систему с длинным названием " * 20
    element = ScreenElement(id="login", name=name, x1=0, y1=0, x2=10, y2=10)
    widget.update_graph({element.id: element}, None)
    assert widget.set_branch_root(element.id)
    QCoreApplication.processEvents()
    assert widget.minimumSizeHint().width() <= 320
    assert widget.scope_label.height() <= widget.scope_label.fontMetrics().height() * 2
    assert name in widget.scope_label.toolTip()
    assert name in widget.scope_label.accessibleName()
    for button in (widget.full_graph_button, widget.back_button):
        assert button.isVisible() and button.isEnabled()
        assert widget.rect().contains(button.mapTo(widget, button.rect().center()))

    class EnglishScope(QTranslator):
        def isEmpty(self):
            return False

        def translate(self, context, source, disambiguation=None, n=-1):
            if context == "ElementGraphWidget":
                return {"Весь граф": "Full graph", "Назад": "Back", "Открыть ветку": "Open branch",
                        "Ветка: {label}": "Branch: {label}"}.get(source, "")
            return ""

    translator = EnglishScope()
    try:
        QCoreApplication.installTranslator(translator)
        widget.retranslate_ui()
        assert widget.scope_label.text() == "Branch: " + name
        assert widget.full_graph_button.text() == "Full graph"
        assert widget.back_button.text() == "Back"
        assert widget.graph_view.branch_root_id == "login"
        assert widget.graph_view.can_go_back
        assert widget.minimumSizeHint().width() <= 320
    finally:
        QCoreApplication.removeTranslator(translator)
