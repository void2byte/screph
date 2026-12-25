"""Actual card controls route to exact local owners without executing UI actions."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow, QMenu, QPushButton, QTabWidget, QWidget

from feedback.draft import FeedbackDraft
from feedback.store import FeedbackStore
from gui.feedback.workspace import FeedbackWorkspace
from gui.feedback.review import ContextReview
from ui_common.support_message_edit import SupportMessageEdit
from ui_common.context_picker.actions import ObservationActions
from ui_common.context_picker.composite import CompositeProvider
from ui_common.context_picker.contracts import Observation, Rect, TargetRef
from ui_common.context_picker.providers import OwnerCandidate


@pytest.fixture
def surface(qtbot, tmp_path):
    window = QMainWindow()
    button = QPushButton("Private caption")
    window.setCentralWidget(button)
    qtbot.addWidget(window)
    window.resize(600, 400)
    window.show()
    settings = SimpleNamespace(get_setting=lambda _key, default=None, **_: default)
    workspace = FeedbackWorkspace(settings, store=FeedbackStore(tmp_path / "draft.json"))
    workspace.register_surface(window, "surface")
    workspace.picker.register_component(button, "button", "Button")
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    review = ContextReview(workspace, editor)
    yield window, button, workspace, review
    workspace.cleanup()


def capture_button(workspace, button):
    picker = workspace.picker
    candidates = picker._registry.at(button.mapToGlobal(button.rect().center()), "surface", button)
    frozen = picker._snapshot(candidates[0])
    workspace.draft.add_observations((frozen,))
    return frozen


def menu_action(review, observation_id, object_name):
    action = review.menu_for(observation_id).findChild(QAction, object_name)
    assert action is not None
    return action


def test_card_reveal_and_refresh_keep_exact_widget_without_executing_it(surface, qtbot):
    window, button, workspace, review = surface
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    old = capture_button(workspace, button)
    assert menu_action(review, old.id, "feedbackRevealSource").isEnabled()
    assert menu_action(review, old.id, "feedbackRefreshSource").isEnabled()
    menu_action(review, old.id, "feedbackRevealSource").trigger()
    assert window.findChild(QWidget, "feedbackRevealedObject") is not None
    assert workspace.draft.observations == (old,) and clicks == []
    button.setEnabled(False)
    menu_action(review, old.id, "feedbackRefreshSource").trigger()
    updated = workspace.draft.observations[0]
    assert updated.id != old.id and updated.target == old.target
    assert json.loads(updated.properties_json)["enabled"] is False
    assert json.loads(old.properties_json)["enabled"] is True
    assert clicks == []
    assert "Private caption" not in updated.properties_json
    menu_action(review, updated.id, "feedbackRefreshSource").trigger()
    assert workspace.draft.observations[0].id != updated.id


def test_removed_widget_and_restored_card_do_not_resolve_another_matching_component(surface):
    window, button, workspace, review = surface
    old = capture_button(workspace, button)
    button.setParent(None)
    impostor = QPushButton("Replacement")
    window.setCentralWidget(impostor)
    workspace.picker.register_component(impostor, "button", "Button")
    assert not workspace.observation_actions.execute(old.id, "refresh")
    assert workspace.draft.observations == (old,)
    workspace.picker.actions.clear()
    workspace.draft = FeedbackDraft.from_dict(workspace.draft.to_dict())
    reveal = menu_action(review, old.id, "feedbackRevealSource")
    refresh = menu_action(review, old.id, "feedbackRefreshSource")
    assert not reveal.isEnabled() and not refresh.isEnabled()
    assert reveal.toolTip()
    button.deleteLater()


def test_tab_route_tracks_exact_page_without_switching_to_it(surface):
    window, button, workspace, review = surface
    tabs = QTabWidget()
    first, second = QWidget(), QWidget()
    tabs.addTab(first, "Private A")
    tabs.addTab(second, "Private B")
    window.setCentralWidget(tabs)
    tabs.show()
    bar = tabs.tabBar()
    point = bar.mapToGlobal(bar.tabRect(1).center())
    candidate = workspace.picker._registry.at(point, "surface", bar)[0]
    assert candidate.kind == "tab"
    frozen = workspace.picker._snapshot(candidate)
    workspace.draft.add_observations((frozen,))
    menu_action(review, frozen.id, "feedbackRevealSource").trigger()
    assert tabs.currentWidget() is first
    assert workspace.observation_actions.execute(frozen.id, "refresh")
    updated = workspace.draft.observations[0]
    assert json.loads(updated.properties_json)["checked"] is False
    tabs.removeTab(tabs.indexOf(second))
    assert not workspace.observation_actions.execute(updated.id, "refresh")


def test_menu_route_never_triggers_action_and_refuses_removed_action(surface):
    window, _, workspace, review = surface
    menu = QMenu(window)
    action = menu.addAction("Private action")
    fired = []
    action.triggered.connect(lambda: fired.append(True))
    menu.popup(window.mapToGlobal(window.rect().center()))
    point = menu.mapToGlobal(menu.actionGeometry(action).center())
    candidate = workspace.picker._registry.at(point, "surface", menu)[0]
    frozen = workspace.picker._snapshot(candidate)
    workspace.draft.add_observations((frozen,))
    # Exercise the exact owner route independently of platform popup grabs.
    # The card gateway separately checks the application gesture guard below.
    updated = workspace.picker.actions.refresh(frozen)
    assert updated.target == frozen.target
    assert fired == []
    menu.removeAction(action)
    with pytest.raises(ValueError):
        workspace.picker.actions.refresh(frozen)
    menu.close()


def test_card_actions_refuse_unfinished_owner_gesture(surface):
    window, button, workspace, review = surface
    old = capture_button(workspace, button)
    workspace.register_surface(window, "surface", can_start=lambda: False)
    assert not workspace.observation_actions.execute(old.id, "reveal")
    assert not workspace.observation_actions.execute(old.id, "refresh")
    assert window.findChild(QWidget, "feedbackRevealedObject") is None
    assert workspace.draft.observations == (old,)


def test_domain_route_composition_refresh_cas_and_cross_entity_refusal(surface):
    window, button, workspace, review = surface
    old = Observation("domain", TargetRef("domain", "fixture", "native", "1", "project"),
                      "surface", "now", "Object", Rect(0, 0, 20, 20), level="domain")
    state = {"revision": 1, "reveal": 0, "mutate": False, "wrong": False}

    class Provider:
        def owns_widget(self, widget):
            return widget is button
        def remember_focus(self, widget):
            pass
        def current_targets(self, surface_id):
            return (OwnerCandidate("object", surface_id, old.label, QRect(0, 0, 20, 20), old.target, lambda: old),)
        def observation_actions(self, item):
            if item.target.owner != "fixture":
                return None
            def reveal():
                state["reveal"] += 1
            def refresh():
                state["revision"] += 1
                if state["mutate"]:
                    workspace.draft.set_text("concurrent edit")
                return replace(item, id="new-" + str(state["revision"]),
                               target=replace(item.target, revision=str(state["revision"]),
                                              key="other" if state["wrong"] else item.target.key))
            return ObservationActions(reveal, refresh)

    composite = CompositeProvider(window, (Provider(),))
    composite._focus_changed(None, button)
    workspace.picker.register_provider(window, composite)
    workspace.draft.add_observations(workspace.picker.capture_current(window))
    menu_action(review, old.id, "feedbackRevealSource").trigger()
    assert state["reveal"] == 1
    state["mutate"] = True
    assert not workspace.observation_actions.execute(old.id, "refresh")
    assert workspace.draft.observations == (old,)
    state["mutate"], state["wrong"] = False, True
    assert not workspace.observation_actions.execute(old.id, "refresh")
    assert workspace.draft.observations == (old,)
    state["wrong"] = False
    assert workspace.observation_actions.execute(old.id, "refresh")
    assert workspace.draft.observations[0].target.revision == "4"
