from pathlib import Path
from types import MethodType, SimpleNamespace
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QMainWindow,
    QToolBar,
    QWidget,
)

from screen_selector.program_mode import ProgramMode
from screen_selector.selector.application.save_profile_service import (
    SAVE_TARGET_INTERNAL,
    SAVE_TARGET_PYAUTOGUI,
    SAVE_TARGET_SCREPH_CV,
    SAVE_TARGET_SCREPH_AUTOMATE,
    build_save_profile_preview,
    format_save_profile_view,
    get_default_save_profile,
    get_save_strategy_for_profile,
    iter_save_target_descriptors,
    project_target_for_program_mode,
    resolve_open_result_kind,
    save_profile_to_dict,
    normalize_save_profile,
    load_user_save_profile,
)
from screen_selector.selector.persistence.save_strategies import ScrephCvSaveStrategy
from screen_selector.selector.application import (
    project_save_flow_service,
    result_open_service,
)
from screen_selector.selector.application.project_state import ProjectState
from screen_selector.selector.main_window import MainWindow
from screen_selector.selector.ui.dialogs.save_settings_dialog import (
    SaveSettingsDialog,
)
from tests.project_state_test_double import ProjectStateRecorder


pytestmark = pytest.mark.usefixtures("qapp")


def test_gui_automation_keeps_gui_runtime_consumers():
    target_ids = {
        item.id
        for item in iter_save_target_descriptors(ProgramMode.GUI_AUTOMATION)
    }

    assert target_ids == {
        SAVE_TARGET_INTERNAL,
        SAVE_TARGET_SCREPH_AUTOMATE,
        SAVE_TARGET_PYAUTOGUI,
    }
    descriptors = iter_save_target_descriptors(ProgramMode.GUI_AUTOMATION)
    no_tools = next(item for item in descriptors if item.id == SAVE_TARGET_INTERNAL)
    assert no_tools.label == "Общий проект"


def test_industrial_replaces_gui_consumers_with_integrated_cv_runtime():
    configured = save_profile_to_dict(get_default_save_profile())
    configured["project_target_by_mode"] = {
        **configured["project_target_by_mode"],
        ProgramMode.GUI_AUTOMATION.value: SAVE_TARGET_PYAUTOGUI,
    }

    industrial_target = project_target_for_program_mode(
        configured,
        ProgramMode.INDUSTRIAL,
    )
    descriptors = iter_save_target_descriptors(ProgramMode.INDUSTRIAL)
    line1, _line2, _action = format_save_profile_view(
        configured,
        program_mode=ProgramMode.INDUSTRIAL,
    )

    assert industrial_target == SAVE_TARGET_SCREPH_CV
    assert project_target_for_program_mode(
        configured,
        ProgramMode.GUI_AUTOMATION,
    ) == SAVE_TARGET_PYAUTOGUI
    assert [item.id for item in descriptors] == [
        SAVE_TARGET_INTERNAL,
        SAVE_TARGET_SCREPH_CV,
        "ros2",
    ]
    assert descriptors[1].label == "Screph Industrial CV (OpenCV / NumPy)"
    assert line1.startswith("IndCV ·")


def test_industrial_save_dialog_offers_cv_runtime_and_no_tools():
    configured = {
        "project_target_by_mode": {
            **get_default_save_profile().project_target_by_mode,
            ProgramMode.GUI_AUTOMATION.value: SAVE_TARGET_PYAUTOGUI,
        },
        "code_tool_mode": "codex_vscode",
        "open_code_tool_after_save": True,
        "save_scope": "current_project",
    }
    dialog = SaveSettingsDialog(
        configured,
        program_mode=ProgramMode.INDUSTRIAL,
    )

    try:
        assert dialog.target_combo.count() == 3
        assert dialog.target_combo.currentData() == SAVE_TARGET_SCREPH_CV
        assert dialog.target_combo.isEnabled() is True
        assert dialog.code_tool_combo.findData("codex_vscode") >= 0
        assert project_target_for_program_mode(
            dialog.result_profile(), ProgramMode.INDUSTRIAL
        ) == SAVE_TARGET_SCREPH_CV
        dialog.target_combo.setCurrentIndex(
            dialog.target_combo.findData(SAVE_TARGET_INTERNAL)
        )
        result = dialog.result_profile()
        assert project_target_for_program_mode(
            result, ProgramMode.INDUSTRIAL
        ) == SAVE_TARGET_INTERNAL
        assert project_target_for_program_mode(
            result, ProgramMode.GUI_AUTOMATION
        ) == SAVE_TARGET_PYAUTOGUI
        assert "GUI-инструменты" in dialog.target_combo.toolTip()
    finally:
        dialog.deleteLater()
        QApplication.instance().processEvents()


def test_other_modes_keep_no_tools_beside_their_cv_runtime():
    for mode in (
        ProgramMode.UAV,
        ProgramMode.GROUND_ROBOTICS,
    ):
        descriptors = iter_save_target_descriptors(mode)
        assert [item.id for item in descriptors] == [
            SAVE_TARGET_INTERNAL,
            SAVE_TARGET_SCREPH_CV,
        ] + (["ros2"] if mode is ProgramMode.UAV else [])
        assert resolve_open_result_kind(
            {
                "project_target_by_mode": {
                    **get_default_save_profile().project_target_by_mode,
                    mode.value: SAVE_TARGET_INTERNAL,
                }
            },
            program_mode=mode,
        ) == "folder"
        assert resolve_open_result_kind(
            {"project_target_by_mode": get_default_save_profile().project_target_by_mode},
            program_mode=mode,
        ) == "cv_workspace"


@pytest.mark.parametrize("target", [SAVE_TARGET_SCREPH_AUTOMATE, SAVE_TARGET_PYAUTOGUI])
def test_general_delivers_gui_consumer_with_its_own_guide_and_script(target):
    from screen_selector.selector.persistence.save_strategies import (
        InputEmulationSaveStrategy, PyAutoGuiSaveStrategy, SaveContext,
    )
    profile = replace(get_default_save_profile(), project_target_by_mode={
        **get_default_save_profile().project_target_by_mode, "general": target,
    })
    assert {item.id for item in iter_save_target_descriptors("general")} == {
        SAVE_TARGET_INTERNAL, SAVE_TARGET_SCREPH_CV,
        SAVE_TARGET_SCREPH_AUTOMATE, SAVE_TARGET_PYAUTOGUI,
        "ros2",
    }
    strategy = get_save_strategy_for_profile(profile, program_mode="general")
    expected = InputEmulationSaveStrategy if target == SAVE_TARGET_SCREPH_AUTOMATE else PyAutoGuiSaveStrategy
    assert isinstance(strategy, expected)
    guide = project_save_flow_service._agent_guide_path_for_save(
        program_mode="general", project_target=target, language_code="ru_RU",
    )
    assert Path(guide).name == f"AGENT_INSTRUCTIONS.{target}.ru_RU.md"
    preview = build_save_profile_preview(profile, program_mode="general")
    assert "main.py" in preview["files"]
    calls = []
    handler = SimpleNamespace(
        _copy_guide=lambda *args: calls.append(("guide", args)),
        _generate_project_main_py=lambda *args: calls.append(("automate", args)),
        _generate_pyautogui_main_py=lambda *args: calls.append(("pyautogui", args)),
    )
    assert strategy.prepare_project(SaveContext(
        project_dir="project", project_name="project", json_path="project/project.json",
        elements=[], agent_guide_path=guide, language_code="ru_RU",
    ), handler)
    assert calls[0][0] == "guide"
    assert calls[1][0] == ("automate" if target == SAVE_TARGET_SCREPH_AUTOMATE else "pyautogui")


def test_retained_incompatible_consumer_is_visible_and_never_replaced():
    from screen_selector.settings_schema import _valid_save_profile_payload
    profile = save_profile_to_dict(get_default_save_profile())
    profile["project_target_by_mode"]["industrial"] = SAVE_TARGET_PYAUTOGUI
    assert _valid_save_profile_payload(profile)
    stored = load_user_save_profile(SimpleNamespace(get_setting=lambda *_a, **_k: profile))
    assert normalize_save_profile(stored).project_target_by_mode["industrial"] == SAVE_TARGET_PYAUTOGUI
    assert "Недоступная среда" in format_save_profile_view(stored, program_mode="industrial")[0]
    with pytest.raises(ValueError, match="unavailable"):
        get_save_strategy_for_profile(stored, program_mode="industrial")
    assert resolve_open_result_kind(stored, program_mode="industrial") == "main_py"
    dialog = SaveSettingsDialog(stored, program_mode="industrial")
    try:
        assert dialog.target_combo.currentData() == SAVE_TARGET_PYAUTOGUI
        assert "Сохранение заблокировано" in dialog.preview_label.text()
        assert not dialog.apply_and_save_button.isEnabled()
        dialog.retranslate_ui()
        assert "Недоступная среда" in dialog.target_combo.currentText()
        assert dialog.result_profile().project_target_by_mode["industrial"] == SAVE_TARGET_PYAUTOGUI
        dialog.target_combo.setCurrentIndex(dialog.target_combo.findData(SAVE_TARGET_SCREPH_CV))
        assert dialog.apply_and_save_button.isEnabled()
        assert dialog.result_profile().project_target_by_mode["industrial"] == SAVE_TARGET_SCREPH_CV
    finally:
        dialog.deleteLater()
        QApplication.instance().processEvents()


@pytest.mark.parametrize("agent_mode", [False, True])
def test_incompatible_delivery_blocks_before_destination_mutation(tmp_path, monkeypatch, agent_mode):
    profile = replace(get_default_save_profile(), project_target_by_mode={
        **get_default_save_profile().project_target_by_mode, "industrial": SAVE_TARGET_PYAUTOGUI,
    })
    monkeypatch.setattr(project_save_flow_service, "has_project_content", lambda _: True)
    monkeypatch.setattr(project_save_flow_service.notifications, "critical", lambda *_args, **_options: None)
    project_state = ProjectStateRecorder()
    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(project_state=project_state),
        _validate_elements=lambda: True,
        get_save_profile=lambda: profile, _current_program_mode=lambda: "industrial",
    )
    destination = tmp_path / "project"
    assert not project_save_flow_service.save_with_current_profile(
        handler, default_project_dir=str(tmp_path),
        destination=(str(destination), "project", str(destination / "project.json")),
        agent_mode=agent_mode,
    )
    assert not destination.exists()
    assert [report.split(":")[0] for report in project_state.reports] == ["failed"]


def test_project_consumer_context_requires_fresh_canonical_alignment():
    from screen_selector.selector.actions import MainWindowActionHandler
    window = SimpleNamespace(mode_transition_service=SimpleNamespace(current_mode="gui_automation"))
    handler = SimpleNamespace(main_window_ref=window)
    with pytest.raises(RuntimeError, match="coordinator_missing"):
        MainWindowActionHandler._current_program_mode(handler)
    current = {"program_mode": "general", "aligned": True, "errors": []}
    window.program_mode_transition_service = SimpleNamespace(
        publish_current_state=lambda: SimpleNamespace(program_runtime=dict(current)),
        last_result=SimpleNamespace(effective_mode="gui_automation"),
    )
    assert MainWindowActionHandler._current_program_mode(handler) == "general"
    current["program_mode"] = "industrial"
    assert MainWindowActionHandler._current_program_mode(handler) == "industrial"
    current["aligned"] = False
    with pytest.raises(RuntimeError, match="unaligned"):
        MainWindowActionHandler._current_program_mode(handler)


def test_general_mode_publishes_the_screph_cv_agent_guide():
    profile = get_default_save_profile()

    strategy = get_save_strategy_for_profile(
        profile,
        program_mode=ProgramMode.GENERAL,
    )
    preview = build_save_profile_preview(
        profile,
        project_name="general_project",
        program_mode=ProgramMode.GENERAL,
    )

    assert isinstance(strategy, ScrephCvSaveStrategy)
    assert "AGENT_INSTRUCTIONS.md" in preview["files"]


def test_agent_guide_uses_active_program_language_and_gui_target():
    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(
            translation_manager=SimpleNamespace(
                get_current_language=lambda: "zh_CN",
            ),
            settings_manager=SimpleNamespace(
                get_setting=lambda *_args, **_kwargs: "ru_RU",
            ),
        )
    )

    language_code = project_save_flow_service._selected_ui_language(handler)
    path = project_save_flow_service._agent_guide_path_for_save(
        program_mode=ProgramMode.GUI_AUTOMATION,
        project_target=SAVE_TARGET_PYAUTOGUI,
        language_code=language_code,
    )

    assert Path(path).name == "AGENT_INSTRUCTIONS.pyautogui.zh_CN.md"


@pytest.mark.parametrize("present", [True, False])
def test_pyautogui_result_only_opens_the_workspace_source(tmp_path, monkeypatch, present):
    from ide_interaction.codegen import workspace_entry
    from screen_selector.selector.persistence.result_project_adapter import (
        SOURCE_PROJECT_DIR_NAME, SOURCE_PROJECT_MARKER,
    )

    source = tmp_path / SOURCE_PROJECT_DIR_NAME
    source.mkdir()
    canonical = source / "project.json"
    canonical.write_text("{}")
    (source / SOURCE_PROJECT_MARKER).write_text(
        '{"role":"canonical_source_project","project_file":"project.json"}'
    )
    (source / "main.py").write_text("raise RuntimeError('wrong source')")
    script = tmp_path / "main.py"
    if present:
        script.write_text("raise RuntimeError('never execute this file')")
    profile = save_profile_to_dict(get_default_save_profile())
    profile["project_target_by_mode"][ProgramMode.GUI_AUTOMATION.value] = SAVE_TARGET_PYAUTOGUI
    window = SimpleNamespace(
        settings_manager=object(), canvas_controller=SimpleNamespace(current_project_file_path=canonical)
    )
    handler = SimpleNamespace(main_window_ref=window, get_save_profile=lambda: profile,
                              _current_program_mode=lambda: ProgramMode.GUI_AUTOMATION)
    opened, warnings = [], []

    def editor(root, project_json, settings_manager):
        assert (root, project_json, settings_manager) == (tmp_path, canonical, window.settings_manager)
        return SimpleNamespace(codegen_widget=SimpleNamespace(_open_code_path=opened.append))

    monkeypatch.setattr(workspace_entry, "_open_codegen_workspace", editor)
    monkeypatch.setattr(workspace_entry, "_present", lambda window: None)
    monkeypatch.setattr(result_open_service.external_tool_service, "open_current_project_folder",
                        lambda *_: pytest.fail("no folder fallback"))
    monkeypatch.setattr(result_open_service.notifications, "warning", lambda *a: warnings.append(a))
    result_open_service.open_result(handler)
    assert opened == ([script] if present else [])
    assert len(warnings) == int(not present)


def test_integrated_cv_target_opens_existing_cv_workspace():
    calls = []
    roi_page = object()

    class _Tabs:
        def indexOf(self, widget):
            return 3 if widget is roi_page else -1

        def setCurrentIndex(self, index):
            calls.append(("tab", index))

    class _Dock:
        def show(self):
            calls.append(("dock", "show"))

        def raise_(self):
            calls.append(("dock", "raise"))

    window = SimpleNamespace(
        capture_tabs=_Tabs(),
        capture_dock=_Dock(),
        cv_panel_scroll=roi_page,
        ensure_capture_ui=lambda **kwargs: calls.append(("ensure", kwargs)),
    )
    handler = SimpleNamespace(
        main_window_ref=window,
        get_save_profile=lambda: get_default_save_profile(),
        _current_program_mode=lambda: ProgramMode.INDUSTRIAL.value,
    )

    result_open_service.open_result(handler)

    assert ("ensure", {"show": False}) in calls
    assert ("tab", 3) in calls
    assert ("dock", "show") in calls


def test_selector_header_shows_active_program_mode(monkeypatch):
    from ui_common.agents_button import AgentsButton

    monkeypatch.setattr(
        "ui_common.agent_ui_hooks.agent_ui_hooks",
        lambda: SimpleNamespace(install_agents_button=AgentsButton),
    )

    class _Settings:
        def __init__(self):
            self.values = {"ai_agent.enabled": False}

        def get_setting(self, key, default=None, expected_type=None):
            value = self.values.get(key, default)
            return expected_type(value) if expected_type else value

        def set_setting(self, key, value):
            self.values[key] = value
            return True

    window = QMainWindow()
    window.settings_manager = _Settings()
    current = {"mode": ProgramMode.INDUSTRIAL.value}
    window.program_mode_transition_service = SimpleNamespace(
        publish_current_state=lambda: SimpleNamespace(
            effective_mode=current["mode"], effective_submode="default",
        )
    )
    transitions = []

    def _transition(mode, *, submode):
        assert submode == "default"
        transitions.append(mode)
        current["mode"] = mode
        return SimpleNamespace(ok=True, error="")

    window.transition_program_mode = _transition
    window.refresh_program_mode_header = MethodType(
        MainWindow.refresh_program_mode_header,
        window,
    )
    window.refresh_window_title = MethodType(MainWindow.refresh_window_title, window)
    window.project_state = SimpleNamespace(state=ProjectState(opening=True))
    window._setup_program_mode_header = MethodType(
        MainWindow._setup_program_mode_header,
        window,
    )
    window._on_program_mode_header_changed = MethodType(
        MainWindow._on_program_mode_header_changed,
        window,
    )

    try:
        window._setup_program_mode_header()

        assert "Промышленное зрение" in window.windowTitle()
        # Several instances run at once: the title names who started this one.
        from ui_common.launch_title import launch_title_details
        assert window.windowTitle().endswith(launch_title_details())
        assert window.program_mode_toolbar.objectName() == "program_mode_header"
        assert (
            window.menuBar().cornerWidget(Qt.Corner.TopRightCorner)
            is window.program_mode_toolbar
        )
        assert (
            window.toolBarArea(window.program_mode_toolbar)
            == Qt.ToolBarArea.NoToolBarArea
        )
        assert window.program_mode_combo.currentData() == ProgramMode.INDUSTRIAL.value
        assert window.agents_button.text() == "Агенты"
        assert window.program_mode_combo.maximumHeight() == 22

        program = window.windowTitle()
        window.project_state.state = ProjectState(
            name="Заказы", path="C:/work/Заказы.json", modified=True)
        window.refresh_program_mode_header()
        assert window.windowTitle() == f"● Заказы — {program}"
        window.project_state.state = ProjectState(name="Заказы", path="C:/work/Заказы.json")
        window.refresh_program_mode_header()
        assert window.windowTitle() == f"Заказы — {program}"

        general_index = window.program_mode_combo.findData(ProgramMode.GENERAL.value)
        window.program_mode_combo.setCurrentIndex(general_index)
        assert transitions == [ProgramMode.GENERAL.value]
        assert current["mode"] == ProgramMode.GENERAL.value
    finally:
        window.deleteLater()
        QApplication.instance().processEvents()


def test_selector_header_fully_contains_canvas_controls_with_feedback(qtbot):
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QScrollArea

    from gui.agent_composition import configure_builtin_agent_ui
    from gui.feedback.header_controls import install_feedback_header
    from screen_selector.selector.ui.canvas.workspace import (
        CanvasPaneWidget, CanvasWorkspaceWidget,
    )

    configure_builtin_agent_ui()
    window = QMainWindow()
    qtbot.addWidget(window)
    window.settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, **kwargs: default,
    )
    window.refresh_program_mode_header = lambda: None
    window.refresh_window_title = lambda: None
    window._on_program_mode_header_changed = lambda index: None
    MainWindow._setup_program_mode_header(window)

    canvas = QWidget()
    scroll = QScrollArea()
    scroll.setWidget(canvas)
    workspace = CanvasWorkspaceWidget(primary_pane=CanvasPaneWidget(
        pane_id="primary", canvas_view=canvas, scroll_area=scroll,
    ))
    window.setCentralWidget(workspace)
    toolbar = window.program_mode_toolbar
    toolbar.insertWidget(toolbar.actions()[0], workspace.controls_widget)
    install_feedback_header(window, lambda target: None)
    window.show()

    for width in (800, 1200, 1600):
        window.resize(width, 400)
        QApplication.instance().processEvents()
        button = workspace.fit_all_button
        assert button.isVisible()
        ancestor = button.parentWidget()
        while ancestor is not None:
            bounds = QRect(button.mapTo(ancestor, button.rect().topLeft()), button.size())
            assert ancestor.rect().contains(bounds), (
                ancestor.objectName(), ancestor.rect(), bounds,
            )
            ancestor = ancestor.parentWidget()
