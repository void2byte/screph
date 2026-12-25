from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QToolButton, QWidget

from screen_selector.capture.ui.clip_group_browser import ClipGroupBrowser
from screen_selector.selector.application.clip_group_bridge import ClipGroupBridge


def _accessory_buttons(bar, action):
    return [button for button in bar.findChildren(QToolButton, "timelineAccessoryButton")
            if button.defaultAction() is action]


class GroupOwner(QObject):
    clip_groups_changed = Signal()
    active_clip_group_changed = Signal(str)
    clip_group_branch_requested = Signal(str)
    frame_selected = Signal(int)

    def __init__(self):
        super().__init__()
        self.clips = [dict(clip_id=f"clip-{i}", label=f"Снимок {i + 1}",
                           frame_count=1, start_frame=i, end_frame=i,
                           asset_id=f"asset-{i}", asset_revision_id="r1",
                           source_start_frame=0, source_path=f"{i}.png")
                      for i in range(297)]
        labels = ["Интерфейс участка", "Склад", "Станок", "Датчики конвейера в цехе",
                  "Обзор", "Заказ", "Пресс", "Линия упаковки", "Чат", "Схема",
                  "Навигация", "Архив", "Настройки"]
        self.groups = [dict(group_id=f"group-{i}", label=label,
                            branch_element_id=f"branch-{i}",
                            member_clip_ids=[c["clip_id"] for c in self.clips[i * 23:(i + 1) * 23]])
                       for i, label in enumerate(labels)]
        self.active_clip_group_id = "group-0"
        self.frames = []
        self.current_frame = 0
        self.activations = []
        self.resolve_branch = lambda branch: branch

    def get_clip_groups(self):
        return deepcopy(self.groups)

    def get_current_frame_number(self):
        return self.current_frame

    def inspect_clip_groups(self):
        return dict(clip_groups=self.get_clip_groups(), clips=deepcopy(self.clips),
                    active_clip_group_id=self.active_clip_group_id)

    def set_clip_group_branch_resolver(self, resolver):
        self.resolve_branch = resolver

    def set_timeline_markup_reference_reader(self, reader):
        self.markup_reader = reader

    def activate_clip_group(self, group_id):
        group = next(g for g in self.groups if g["group_id"] == group_id)
        if not self.resolve_branch(group["branch_element_id"]):
            return False
        self.active_clip_group_id = group_id
        self.activations.append(group_id)
        self.active_clip_group_changed.emit(group_id)
        self.clip_group_branch_requested.emit(group["branch_element_id"])
        return True

    def go_to_frame(self, frame_index):
        self.current_frame = frame_index
        self.frames.append(frame_index)
        group = next(g for g in self.groups if f"clip-{frame_index}" in g["member_clip_ids"])
        self.active_clip_group_id = group["group_id"]
        self.active_clip_group_changed.emit(self.active_clip_group_id)
        self.frame_selected.emit(frame_index)


def test_group_browser_collapses_297_clips_and_navigates_without_mutation(qtbot):
    owner = GroupOwner()
    before = owner.inspect_clip_groups()
    browser = ClipGroupBrowser(owner)
    qtbot.addWidget(browser)
    browser.resize(700, browser.sizeHint().height())
    browser.show()
    assert browser.tree.topLevelItemCount() == 13
    assert sum(browser.tree.topLevelItem(i).childCount() for i in range(13)) == 297
    # Reveal only the current frame's group; the other sections stay compact.
    assert all(not browser.tree.topLevelItem(i).isExpanded() for i in range(1, 13))
    assert not browser.source_lane_visible
    assert browser.height() < 220
    group = browser.tree.topLevelItem(3)
    browser.tree.scrollToItem(group)
    qtbot.mouseClick(browser.tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=browser.tree.visualItemRect(group).center())
    assert owner.activations == ["group-3"]
    assert owner.frames == []
    group.setExpanded(True)
    child = group.child(2)
    browser.tree.scrollToItem(child)
    qtbot.mouseClick(browser.tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=browser.tree.visualItemRect(child).center())
    assert owner.frames == [71]
    qtbot.mouseClick(browser.all_clips, Qt.MouseButton.LeftButton)
    assert browser.source_lane_visible
    assert owner.clips == before["clips"]
    assert owner.groups == before["clip_groups"]


def test_group_browser_follows_frame_and_clears_stale_rows(qtbot):
    owner = GroupOwner()
    browser = ClipGroupBrowser(owner)
    qtbot.addWidget(browser)
    owner.go_to_frame(296)
    assert browser.tree.currentItem().data(0, Qt.ItemDataRole.UserRole) == ("group-12", "clip-296")
    assert owner.activations == []
    owner.groups = []
    owner.clip_groups_changed.emit()
    assert browser.tree.topLevelItemCount() == 0
    assert browser.tree.isHidden() and not browser.empty_label.isHidden()
    assert browser.source_lane_visible


class GraphProjection(QObject):
    branch_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.graph_view = self
        self.branch_root_id = None
        self.selected = None
        self.focus_count = 0

    def set_branch_root(self, branch):
        if branch != self.branch_root_id:
            self.branch_root_id = branch
            self.branch_changed.emit(branch or "")
        return True

    def select_element(self, branch):
        self.selected = branch

    def focus_selection(self):
        self.focus_count += 1


def test_clip_graph_bridge_uses_presentation_and_owner_without_source_switch(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    owner, graph = GroupOwner(), GraphProjection()
    window.screen_capture_widget = SimpleNamespace(controller=owner)
    window.canvas_controller = SimpleNamespace(elements_cache={
        f"branch-{i}": SimpleNamespace(uuid_val=f"key-{i}") for i in range(13)})
    revealed = []
    window.info_panel_controller = SimpleNamespace(view=SimpleNamespace(
        element_graph=graph, show_element_graph=lambda: revealed.append(True)))
    bridge = ClipGroupBridge(window)
    assert owner.resolve_branch("branch-3") == owner.resolve_branch("key-3") == "branch-3"
    with pytest.raises(ValueError, match="missing"):
        owner.resolve_branch("missing")
    owner.activate_clip_group("group-3")
    assert graph.branch_root_id == graph.selected == "branch-3"
    assert len(revealed) == 1
    assert owner.frames == []
    graph.set_branch_root("branch-5")
    assert owner.active_clip_group_id == "group-3"
    assert owner.activations == ["group-3"]
    revealed_before_frame = len(revealed)
    owner.go_to_frame(296)
    assert graph.branch_root_id == "branch-5"
    assert graph.selected == "branch-3"
    assert len(revealed) == revealed_before_frame
    assert bridge.parent() is window
    owner.groups = []
    owner.clip_groups_changed.emit()
    assert graph.branch_root_id == "branch-5"
    graph.set_branch_root("user-branch")
    owner.clip_groups_changed.emit()
    assert graph.branch_root_id == "user-branch"


def test_original_clip_lane_toggle_is_transient_and_preserves_timeline(qtbot):
    from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
    from screen_selector.cv.timeline.settings import TimelineModuleSettings

    owner = GroupOwner()
    source = SimpleNamespace(get_timeline_media_clips=lambda: owner.clips)
    timeline = CVAdvancedTimelineWidget(frame_source=source, settings=TimelineModuleSettings())
    qtbot.addWidget(timeline)
    timeline.set_frame_count(297)
    before = deepcopy(owner.clips)
    def ids():
        return [track.descriptor.track_id for track in timeline._build_track_slices()[0]]
    assert "builtin.media_clips" in ids()
    timeline.set_media_clip_lane_visible(False)
    assert "builtin.media_clips" not in ids()
    timeline.set_media_clip_lane_visible(True)
    assert "builtin.media_clips" in ids()
    assert owner.clips == before
    assert "builtin.media_clips" not in timeline._settings.hidden_tracks
    timeline.cleanup()


def test_group_window_survives_timeline_portals_and_recreation(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout
    from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
    from tests.test_capture_ui_timeline_refresh import (
        _build_parent_widget, _DummyTranslationManager,
    )
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    parent = _build_parent_widget()
    qtbot.addWidget(parent)
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    manager.setup_ui(QHBoxLayout(parent))
    owner = GroupOwner()
    manager.bind_clip_groups(owner)
    browser = manager.clip_group_browser
    window = manager.clip_group_window
    action = manager.clip_group_action
    assert window.isHidden()
    assert browser.parentWidget() is window
    assert manager._timeline_slot_layout.indexOf(browser) == -1
    assert not manager.capture_bar._media_clip_lane_visible
    parent.show()
    buttons = _accessory_buttons(manager.capture_bar, action)
    assert len(buttons) == 1
    assert buttons[0].accessibleName() and buttons[0].toolTip()
    # The settings page is an entry of the strip's view menu, not one more button.
    settings_action = manager.timeline_settings_action
    view_menu = manager.capture_bar.header_bar.presentation_toolbar.view_menu
    assert _accessory_buttons(manager.capture_bar, settings_action) == []
    assert view_menu.actions()[-1] is settings_action
    assert settings_action.text() and settings_action.toolTip() and not settings_action.icon().isNull()
    for mode in ("compact", "on_hover", "expanded"):
        manager.capture_bar.presentation_controller.set_presentation_mode(mode)
        assert buttons[0].isVisible() and view_menu.actions()[-1] is settings_action
    requested = []
    manager.timeline_settings_clicked.connect(lambda: requested.append(True))
    settings_action.trigger()
    assert requested == [True]
    buttons[0].click()
    assert window.isVisible() and action.isChecked()
    owner.go_to_frame(296)
    window.close()
    assert not action.isChecked()
    owner.go_to_frame(71)
    buttons[0].click()
    assert manager.clip_group_browser is browser
    assert browser.tree.currentItem().data(0, Qt.ItemDataRole.UserRole) == ("group-3", "clip-71")
    owner.activate_clip_group("group-5")
    window.close()
    buttons[0].click()
    assert browser.tree.currentItem().data(0, Qt.ItemDataRole.UserRole) == ("group-5", "")
    host = QWidget()
    qtbot.addWidget(host)
    QVBoxLayout(host)
    manager.mount_timeline_presentation(host)
    assert browser.parentWidget() is window
    assert host.layout().indexOf(browser) == -1
    browser.all_clips.setChecked(True)
    assert manager.capture_bar._media_clip_lane_visible
    manager.refresh_timeline_implementation()
    assert manager.clip_group_browser is browser
    assert manager.clip_group_window is window and window.isVisible()
    assert manager.capture_bar._media_clip_lane_visible
    buttons = _accessory_buttons(manager.capture_bar, action)
    assert len(buttons) == 1
    view_menu = manager.capture_bar.header_bar.presentation_toolbar.view_menu
    assert view_menu.actions().count(manager.timeline_settings_action) == 1
    manager.release_timeline_presentation(host)
    assert browser.parentWidget() is window
    assert manager._timeline_slot_layout.indexOf(browser) == -1
    assert len(manager.capture_bar.findChildren(QToolButton, "timelineAccessoryButton")) == 1
    manager.cleanup()
    assert window.isHidden() and not action.isEnabled()
    assert manager.clip_group_window is None and manager.clip_group_browser is None


def test_legacy_timeline_accessory_uses_same_action_and_no_duplicate_button(qtbot):
    from PySide6.QtGui import QAction
    from screen_selector.capture.ui.capture_timeline_record_bar import CaptureTimelineRecordBar
    bar = CaptureTimelineRecordBar()
    qtbot.addWidget(bar)
    action = QAction("Клипы по разделам графа", bar)
    action.setCheckable(True)
    settings = QAction("Настройки таймлайна", bar)
    for _ in range(2):
        bar.set_timeline_accessory_actions([action, settings])
    buttons = bar.findChildren(QToolButton, "timelineAccessoryButton")
    assert [button.defaultAction() for button in buttons] == [action, settings]
    buttons[0].click()
    assert action.isChecked()
    bar.set_timeline_accessory_actions([settings])
    assert buttons[0].defaultAction() is settings and buttons[1].isHidden()
    bar.set_timeline_accessory_actions([])
    assert all(button.isHidden() for button in buttons)
