"""Geometry contracts for the regrouped Selector, Capture and CV actions."""

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QPushButton, QScrollArea, QVBoxLayout, QWidget

from screen_selector.capture.domain.media_source_history import MediaSourceHistoryStore
from screen_selector.capture.ui.media_source_picker import _MediaSourcePickerDialog
from screen_selector.cv.action_consumer.ui.review_panel import ActionCvReviewPanel
from screen_selector.cv.pipeline.models import PipelineSpec
from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
from screen_selector.selector.ui.tools.panel import ToolsPanel


class _Settings:
    def get_setting(self, _key, default=None, **_kwargs):
        return default

    def set_setting(self, *_args, **_kwargs):
        pass


def _font(widget):
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
        widget.setFont(QFont("Segoe UI", 10))


def _rect(widget, root):
    return QRect(widget.mapTo(root, QPoint()), widget.size())


def _same_row(root, controls):
    rects = [_rect(control, root) for control in controls]
    # Text labels and icon controls have different native height hints; a
    # shared row means overlapping vertical extents, not identical centers.
    assert max(rect.top() for rect in rects) <= min(rect.bottom() for rect in rects)
    for previous, following in zip(rects, rects[1:]):
        assert previous.right() < following.left()
    for rect in rects:
        assert root.rect().contains(rect)


@pytest.mark.parametrize("expanded", [False, True])
def test_selector_related_actions_share_rows_without_losing_advanced_visibility(qtbot, expanded):
    panel = ToolsPanel(settings_manager=_Settings())
    _font(panel)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setWidget(panel)
    scroll.resize(174, 800)
    panel.advanced_toggle.setChecked(expanded)
    scroll.show()
    qtbot.waitUntil(lambda: panel.height() > 800)

    _same_row(panel, [panel.magnifier_btn, panel.zoom_fit_btn, panel.fullscreen_btn])
    _same_row(panel, [panel.new_project_btn, panel.load_btn, panel.save_btn])
    if expanded:
        _same_row(panel, [panel.update_bg_button, panel.voice_annotate_btn])
        _same_row(panel, [panel.settings_btn, panel.project_folder_btn])
    assert panel.update_bg_button.isVisibleTo(panel) is expanded
    assert panel.project_folder_btn.isVisibleTo(panel) is expanded
    assert panel.voice_annotate_btn.isVisibleTo(panel)
    assert scroll.horizontalScrollBar().maximum() == 0


@pytest.mark.parametrize("width", [540, 960])
def test_media_actions_belong_to_source_column_and_leave_history_full_height(qtbot, tmp_path, width):
    dialog = _MediaSourcePickerDialog(
        "", history_store=MediaSourceHistoryStore(tmp_path / "history.json")
    )
    qtbot.addWidget(dialog)
    _font(dialog)
    dialog.resize(width, 540)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.source_list.height() > 300)
    source_rect = _rect(dialog.source_list, dialog)
    controls = [dialog.add_files_btn, dialog.add_folder_btn]
    _same_row(dialog, controls)
    for button in controls:
        rect = _rect(button, dialog)
        assert source_rect.left() <= rect.left() <= source_rect.right()
        assert rect.bottom() < source_rect.top()
    assert dialog.width() == width
    assert dialog.minimumSizeHint().width() <= width


@pytest.mark.parametrize("width", [740, 1180])
def test_action_cv_navigation_shares_row_and_preview_owns_spare_height(qtbot, width):
    panel = ActionCvReviewPanel()
    qtbot.addWidget(panel)
    _font(panel)
    panel.resize(width, 620)
    panel.show()
    qtbot.waitUntil(lambda: panel.evidence_tabs.height() > 300)
    _same_row(panel, [
        panel.previous_action_button, panel.next_action_button,
        panel.next_review_button, panel.zoom_out_button,
        panel.zoom_fit_button, panel.zoom_in_button,
    ])
    assert panel.width() == width
    assert panel.details_label.height() <= panel.details_label.sizeHint().height()
    before = panel.evidence_tabs.height()
    panel.resize(width, 720)
    qtbot.waitUntil(lambda: panel.evidence_tabs.height() >= before + 90)


@pytest.mark.parametrize("width", [520, 960])
def test_pipeline_presets_use_readable_column_and_keep_recorded_sibling_ids(qtbot, monkeypatch, width):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    host = QWidget()
    qtbot.addWidget(host)
    _font(host)
    layout = QVBoxLayout(host)
    editor = PipelineEditor(host)
    layout.addWidget(editor)
    editor.hydrate_spec(PipelineSpec())
    editor.presets_group.setExpanded(True)
    editor.preset_box.addItem("Границы объектов")
    host.resize(width, 620)
    host.show()
    qtbot.waitUntil(lambda: editor.steps_list.height() > 300)
    content = editor.presets_group._content
    assert editor.preset_box.width() == content.width()
    assert host.width() == width
    assert host.minimumSizeHint().width() <= width
    for button in (editor.save_preset_btn, editor.import_presets_btn,
                   editor.export_presets_btn, editor.delete_preset_btn):
        assert content.rect().contains(_rect(button, content))
        assert _rect(button, content).top() > editor.preset_box.geometry().bottom()
    unnamed = [child for child in content.children()
               if isinstance(child, QPushButton) and not child.objectName()]
    assert unnamed == [editor.save_preset_btn, editor.delete_preset_btn,
                       editor.export_presets_btn, editor.import_presets_btn]
    if width == 960:
        _same_row(editor, [editor.add_btn, editor.up_btn, editor.down_btn,
                           editor.steps_summary_lbl])
