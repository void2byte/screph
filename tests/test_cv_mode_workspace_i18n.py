from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QLabel, QToolButton

from screen_selector.cv.history import integration as history_integration
from screen_selector.cv.panel import translation as cv_translation
from screen_selector.cv.panel.general_image_workspace import (
    GeneralImageCvWorkspace,
)
from screen_selector.cv.panel.ground_robotics_workspace import (
    GroundRoboticsCvWorkspace,
)
from screen_selector.cv.panel.gui_automation_workspace import (
    GuiAutomationCvWorkspace,
)
from screen_selector.cv.panel.industrial_workspace import IndustrialCvWorkspace
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.cv.panel.uav_workspace import UavCvWorkspace
from screen_selector.cv.panel.video_workspace import VideoCvWorkspace
from screen_selector.selector.ui.cv_panel import CVPanel


def _translated(language: dict[str, str]):
    return lambda context, source: f"{language['code']}:{context}:{source}"


def test_main_cv_panel_retranslates_every_installed_mode_workspace(monkeypatch):
    calls: list[str] = []

    class _Workspace:
        def __init__(self, name: str) -> None:
            self.name = name

        def retranslate_ui(self) -> None:
            calls.append(self.name)

    names = ("general", "gui", "industrial", "uav", "ground", "video")
    workspaces = [_Workspace(name) for name in names]
    panel = SimpleNamespace(
        panel_role=CVPanelRole.MAIN_ROI,
        general_image_cv_workspace=workspaces[0],
        gui_automation_cv_workspace=workspaces[1],
        industrial_cv_workspace=workspaces[2],
        uav_cv_workspace=workspaces[3],
        ground_robotics_cv_workspace=workspaces[4],
        video_cv_workspace=workspaces[5],
    )
    panel._mode_workspace_widgets = lambda: CVPanel._mode_workspace_widgets(panel)
    monkeypatch.setattr(cv_translation, "retranslate_panel", lambda owner: None)
    monkeypatch.setattr(
        cv_translation,
        "retranslate_selection_context_status",
        lambda owner: calls.append("selection-status"),
    )

    CVPanel.retranslate_ui(panel)

    assert calls == [*names, "selection-status"]


def test_mode_workspaces_refresh_visible_static_labels_in_place(monkeypatch, qtbot):
    language = {"code": "old"}
    monkeypatch.setattr(QCoreApplication, "translate", _translated(language))
    for workspace_type in (
        GeneralImageCvWorkspace,
        GuiAutomationCvWorkspace,
        GroundRoboticsCvWorkspace,
        IndustrialCvWorkspace,
        UavCvWorkspace,
    ):
        monkeypatch.setattr(workspace_type, "refresh_from_panel", lambda self: {})
    monkeypatch.setattr(
        "screen_selector.cv.panel.video_workspace.cv_app_mode_for_panel",
        lambda panel, *, context: None,
    )
    panel = SimpleNamespace(mw=SimpleNamespace())
    workspaces = [
        GeneralImageCvWorkspace(panel),
        GuiAutomationCvWorkspace(panel),
        GroundRoboticsCvWorkspace(panel),
        IndustrialCvWorkspace(panel),
        UavCvWorkspace(panel),
        VideoCvWorkspace(panel),
    ]
    for workspace in workspaces:
        qtbot.addWidget(workspace)

    language["code"] = "zh"
    for workspace in workspaces:
        workspace.retranslate_ui()

    general, gui, ground, industrial, uav, video = workspaces
    assert general.group.title().startswith("zh:GeneralImageCvWorkspace:")
    assert general.prepare_promotion_patch_btn.text().startswith("zh:")
    assert gui.group.title().startswith("zh:GuiAutomationCvWorkspace:")
    assert ground.group.title().startswith("zh:GroundRoboticsCvWorkspace:")
    assert industrial.workspace_tabs.tabText(0).startswith(
        "zh:IndustrialCvWorkspace:"
    )
    assert industrial.plan_parameter_diff_table.horizontalHeaderItem(0).text().startswith(
        "zh:IndustrialCvWorkspace:"
    )
    assert uav.workspace_tabs.tabText(0).startswith("zh:UavCvWorkspace:")
    assert uav.preflight_btn.text().startswith("zh:UavCvWorkspace:")
    assert video.group.findChild(QToolButton).text().startswith(
        "zh:VideoCvWorkspace:"
    )
    assert video.scope_box.itemText(0).startswith("zh:VideoCvWorkspace:")
    assert video._provider_header_label.text().startswith("zh:VideoCvWorkspace:")


def test_selection_context_status_retranslates_from_semantic_state(
    monkeypatch,
    qtbot,
):
    language = {"code": "old"}
    monkeypatch.setattr(
        history_integration.QCoreApplication,
        "translate",
        _translated(language),
    )
    label = QLabel()
    qtbot.addWidget(label)
    panel = SimpleNamespace(selection_context_status_label=label)
    history_integration.mark_context_stale(panel, "timeline_changed")
    assert label.text().startswith("old:CVHistoryIntegration:")

    language["code"] = "zh"
    cv_translation.retranslate_selection_context_status(panel)

    assert panel._selection_context_status == "stale"
    assert panel._selection_context_stale_reason == "timeline_changed"
    assert label.text().startswith("zh:CVHistoryIntegration:")
    assert "zh:CVHistoryIntegration:таймлайн изменён" in label.text()

    history_integration.mark_context_edit_pending(panel)
    language["code"] = "fr"
    cv_translation.retranslate_selection_context_status(panel)
    assert panel._selection_context_status == "editing"
    assert label.text().startswith("fr:CVHistoryIntegration:")
