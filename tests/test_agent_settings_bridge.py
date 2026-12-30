import os

from types import SimpleNamespace
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


from PySide6.QtWidgets import QApplication, QMainWindow, QLineEdit, QStatusBar


from ai_agent.adapters.settings_presentation import presentation_steps

from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus

from gui.agent_settings_bridge import notify_committed, receipt_target, reveal_receipt

_APP = QApplication.instance() or QApplication([])


@pytest.fixture(scope="module", autouse=True)
def translation_owner(tmp_path_factory):
    from settings_modules.settings_manager import SettingsManager
    from i18n.translation_manager import cleanup_translation_manager, get_translation_manager

    manager = SettingsManager(
        str(tmp_path_factory.mktemp("settings_translation") / "settings.json")
    )
    get_translation_manager(manager)
    yield
    cleanup_translation_manager()


class Host(QMainWindow):

    def __init__(self):

        super().__init__()

        self.status_bar = QStatusBar(self)

        self.setStatusBar(self.status_bar)

        self.editor = QLineEdit("unsaved draft", self)

        self.setCentralWidget(self.editor)

        self.commits = []

    def _on_selector_settings_committed(self, payload):

        self.commits.append(payload)

    def resolve_agent_setting_target(self, key, result):

        return receipt_target(self, key, result)


def test_owner_notification_preserves_ui_draft_and_reports_live_apply_honestly():

    host = Host()

    receipt = notify_committed(host, {"ui.scale": 125})

    assert host.commits == [{"ui": {"scale": 125}}]

    assert host.editor.text() == "unsaved draft"

    assert receipt["applied"] == "owner_notified"

    assert receipt["verified_live_keys"] == []

    host.close()


def test_settings_receipt_steps_use_owner_target_and_restore_visibility():

    host = Host()

    result = ActionResult(
        status=ActionStatus.APPLIED,
        kind="settings.set_non_secret_value",
        competence="settings_dependencies",
        output_payload={
            "key": "ui.scale",
            "before": 100,
            "after": 125,
            "persisted": True,
            "applied": "owner_notified",
        },
    )

    steps = presentation_steps(
        SimpleNamespace(host_main_window=host),
        ActionRequest(kind=result.kind, input_payload={"key": "ui.scale"}),
        result,
    )

    assert len(steps) == 1

    target = steps[0].resolve()

    assert target.objectName() == "agentSettingsReceipt"

    assert "125" in target.text()

    restore = steps[0].reveal()

    assert host.isVisible() and target.isVisible()

    restore()

    assert not host.isVisible()

    assert host.editor.text() == "unsaved draft"

    host.close()


def test_real_selector_bindings_sync_changed_fields_preserve_unrelated_draft_and_block_conflict(
    tmp_path,
):

    import pytest

    from PySide6.QtCore import QSignalBlocker

    from gui.agent_setting_bindings import (
        register_page,
        prepare_commit,
        sync_committed,
        control_target,
    )

    from settings_modules.agent_settings import AgentSettingError

    from settings_modules.settings_manager import SettingsManager

    from settings_modules.tabs.selection_settings_tab import SelectionSettingsTab

    from settings_modules.tabs.ui_settings_tab import UISettingsTab

    manager = SettingsManager(str(tmp_path / "settings.json"))

    host = Host()

    host.settings_manager = manager

    selection = SelectionSettingsTab(manager)

    ui = UISettingsTab(manager)

    host.selector_settings_widget = SimpleNamespace(selection_tab=selection, ui_tab=ui)

    register_page(host, "selector_settings_widget", host.selector_settings_widget)

    with QSignalBlocker(selection.default_color_edit):

        selection.default_color_edit.setText("#123456")

    key = "selector.canvas.cursor_hints_enabled"

    prepare_commit(host, {key: False})

    manager.set_setting(key, False)

    sync_committed(host, {key: False})

    assert selection.cursor_hints_enabled_checkbox.isChecked() is False

    assert selection.default_color_edit.text() == "#123456"

    assert control_target(host, key) is selection.cursor_hints_enabled_checkbox

    assert (
        selection.get_settings()["selector"]["canvas"]["cursor_hints_enabled"] is False
    )

    with pytest.raises(AgentSettingError, match="ui_draft_conflict"):

        prepare_commit(host, {"selection.style.default_color": "#abcdef"})

    assert manager.get_setting("selection.style.default_color") != "#abcdef"

    selection.close()

    ui.close()

    host.close()


def test_real_agent_page_bindings_sync_cooldown_without_overwriting_draft(tmp_path):

    from PySide6.QtCore import QSignalBlocker

    from ai_agent.settings_tab import AIAgentSettingsTab

    from gui.agent_setting_bindings import register_page, prepare_commit, sync_committed

    from settings_modules.settings_manager import SettingsManager

    manager = SettingsManager(str(tmp_path / "settings.json"))

    host = Host()

    host.settings_manager = manager

    page = AIAgentSettingsTab(manager)

    host.agent_settings_tab = page

    register_page(host, "agent_settings_tab", page)

    with QSignalBlocker(page.proactive_priority_control):

        page.proactive_priority_control.set_value(77)

    key = "ai_agent.proactive.cooldown_seconds"

    prepare_commit(host, {key: 45})

    manager.set_setting(key, 45)

    sync_committed(host, {key: 45})

    assert page.proactive_cooldown_control.value() == 45

    assert page.proactive_priority_control.value() == 77

    assert page.get_config()["ai_agent"]["proactive"]["cooldown_seconds"] == 45

    page.close()

    host.close()


def test_parent_patch_checks_loaded_child_draft_before_write(tmp_path):

    import pytest

    from PySide6.QtCore import QSignalBlocker

    from ai_agent.settings_tab import AIAgentSettingsTab

    from gui.agent_setting_bindings import register_page, prepare_commit, sync_committed

    from settings_modules.agent_settings import AgentSettingError

    from settings_modules.settings_manager import SettingsManager

    manager = SettingsManager(str(tmp_path / "settings.json"))

    host = Host()
    host.settings_manager = manager

    page = AIAgentSettingsTab(manager)
    host.agent_settings_tab = page

    register_page(host, "agent_settings_tab", page)

    patch = {
        "ai_agent.proactive": {
            "min_priority": 33,
            "cooldown_seconds": 45,
            "snooze_minutes": 10,
            "repeat_escalation_count": 3,
            "repeat_priority_boost": 15,
        }
    }

    with QSignalBlocker(page.proactive_cooldown_control):
        page.proactive_cooldown_control.set_value(70)

    with pytest.raises(AgentSettingError, match="ui_draft_conflict"):
        prepare_commit(host, patch)

    with QSignalBlocker(page.proactive_cooldown_control):
        page.proactive_cooldown_control.set_value(
            manager.get_setting("ai_agent.proactive.cooldown_seconds")
        )

    prepare_commit(host, patch)

    manager.set_setting("ai_agent.proactive", patch["ai_agent.proactive"])

    sync_committed(host, patch)

    assert page.proactive_cooldown_control.value() == 45

    assert page.proactive_priority_control.value() == 33

    page.close()
    host.close()


def test_additional_owner_pages_register_and_preserve_drafts(tmp_path):

    from gui.agent_setting_bindings import register_page, prepare_commit, sync_committed

    from settings_modules.settings_manager import SettingsManager

    from gui.training_execution_settings_tab import TrainingExecutionSettingsTab

    from gui.ide_interaction_tab import IdeInteractionTab

    from gui.cv_settings_tab import CVSettingsTab

    from gui.tray_app_tab import TrayAppTab

    from gui.logging_settings_tab import LoggingSettingsTab

    from gui.llm_settings_tab import LLMSettingsTab

    manager = SettingsManager(str(tmp_path / "settings.json"))

    host = Host()
    host.settings_manager = manager

    pages = []

    for attr, cls, key, value in (
        (
            "training_execution_settings_tab",
            TrainingExecutionSettingsTab,
            "training.execution.ray.num_workers",
            4,
        ),
        (
            "ide_interaction_tab",
            IdeInteractionTab,
            "agent_handoff.retention_settled_age_days",
            45,
        ),
        ("cv_settings_tab", CVSettingsTab, "cv.panel.preview_max_size", 256),
        ("tray_app_tab", TrayAppTab, "tray.primary_action", "open_settings"),
        (
            "logging_settings_tab",
            LoggingSettingsTab,
            "logging.crash_reports.keep_reports",
            15,
        ),
        ("llm_settings_tab", LLMSettingsTab, "cv.autotune.llm.max_tokens", 1234),
    ):

        page = cls(manager)
        pages.append(page)
        setattr(host, attr, page)

        register_page(host, attr, page)

        patch = {key: value}
        if key == "cv.autotune.llm.max_tokens":
            patch["cv.autotune.llm.use_global_generation_params"] = True
        prepare_commit(host, patch)
        for setting_key, setting_value in patch.items():
            manager.set_setting(setting_key, setting_value)
        sync_committed(host, patch)

        assert any(
            b.values().get(key) == value for b in host._agent_setting_bindings.values()
        )

    for page in pages:
        page.close()

    host.close()


@pytest.mark.parametrize("changed_key", ["shortcuts.bindings", "shortcuts.global_enabled"])
def test_shortcuts_projection_preserves_unaddressed_draft(tmp_path, changed_key):
    from gui.agent_setting_bindings import register_page, prepare_commit, sync_committed
    from gui.hotkeys_settings_tab import HotkeysSettingsTab
    from gui.shortcut_catalog import shortcut_rows
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
    from settings_modules.settings_manager import SettingsManager
    from PySide6.QtGui import QKeySequence

    manager = SettingsManager(str(tmp_path / "keys.json"))
    service = get_shortcut_service(manager)
    page = HotkeysSettingsTab(manager, service, shortcut_rows)
    host = Host()
    host.settings_manager = manager
    host.hotkeys_settings_tab = page
    register_page(host, "hotkeys_settings_tab", page)
    try:
        if changed_key == "shortcuts.bindings":
            page.editor.global_enabled.setChecked(False)
            patch = {changed_key: {"tray.screenshot": "Alt+F10"}}
        else:
            page.editor.tree.setCurrentItem(page.editor._items["canvas.intent.element"])
            page.editor.key_edit.setKeySequence(QKeySequence("B"))
            patch = {changed_key: False}
        prepare_commit(host, patch)
        assert manager.set_setting(changed_key, patch[changed_key])
        sync_committed(host, patch)
        assert not page._stale
        assert not page.editor.global_enabled.isChecked()
        if changed_key == "shortcuts.bindings":
            assert page.editor.bindings()["tray.screenshot"] == "Alt+F10"
            assert page._loaded_enabled is True
        else:
            assert page.editor.bindings()["canvas.intent.element"] == "B"
            assert page._loaded["canvas.intent.element"] == "Alt+1"
        assert page.editor.apply_button.isEnabled()
    finally:
        page.close()
        host.close()


def test_pure_input_projection_preserves_draft_updates_labels_and_rejects_clamps(
    monkeypatch,
):
    import pytest
    from PySide6.QtWidgets import (
        QWidget,
        QComboBox,
        QSpinBox,
        QSlider,
        QLabel,
        QLineEdit,
    )
    from gui.agent_settings_bindings.input import bind_input
    from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui.input_emulation_tab import (
        MouseSpeedEdit,
    )
    from settings_modules.agent_settings import AgentSettingError
    from screph_input import settings as owner
    from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui.typing_settings import (
        TypingSettingsWidget,
    )

    page = QWidget()
    for attr, data in (
        ("connection_mode_combo", "hid"),
        ("usb_profile_combo", "compatible"),
        ("monitor_combo", 0),
    ):
        widget = QComboBox(page)
        widget.addItem(str(data), data)
        setattr(page, attr, widget)
    page.baud_edit = QSpinBox(page)
    page.baud_edit.setRange(1, 200000)
    page.baud_edit.setValue(115200)
    for attr in ("tracks_path", "avrdude_path_edit", "hex_path_edit"):
        setattr(page, attr, QLineEdit("draft", page))
    page.port_combo = QComboBox(page)
    page.port_combo.setEditable(True)
    page.port_combo.setCurrentText("COM7")
    page.typing_slider = QSlider(page)
    page.typing_slider.setRange(5, 20)
    page.typing_slider.setValue(10)
    page.typing_value_label = QLabel("1.0", page)
    page.mouse_speed = MouseSpeedEdit(page)
    page.mouse_speed.set_duration(1.0)
    page.typing_preferences = TypingSettingsWidget(page)
    page._loaded_input_settings = {"typing_speed": 1.0, "mouse_move_duration": 1.0}
    page._get_current_port = page.port_combo.currentText
    page._get_connection_mode = page.connection_mode_combo.currentData
    page._update_connection_mode_ui = lambda: None
    monkeypatch.setattr(
        owner,
        "load_input_emulation_settings",
        lambda **_: dict(page._loaded_input_settings),
    )
    binding = bind_input(page)
    with pytest.raises(AgentSettingError, match="ui_value_precision"):
        binding.validate_projection({"INPUT_EMULATION.typing_speed": 1.15})
    with pytest.raises(AgentSettingError, match="ui_value_out_of_range"):
        binding.validate_projection({"INPUT_EMULATION.typing_speed": 3.0})
    binding.validate_projection({"INPUT_EMULATION.typing_speed": 1.5})
    binding.sync({"INPUT_EMULATION.typing_speed": 1.5})
    assert page.typing_slider.value() == 15 and page.typing_value_label.text() == "1.5"
    assert page._loaded_input_settings["typing_speed"] == 1.5
    assert page.tracks_path.text() == "draft"
    assert binding.stored_values()["INPUT_EMULATION.typing_speed"] == 1.5
    key = "INPUT_EMULATION.mouse_move_duration"
    binding.validate_projection({key: 1 / 10.4})
    binding.sync({key: 1 / 10.4})
    assert page.mouse_speed.text() == "10.4"
    assert binding.values()[key] == 1 / 10.4
    assert page._loaded_input_settings["mouse_move_duration"] == 1 / 10.4
    page.close()


def test_loaded_page_allows_backend_only_sibling_and_rejects_real_writer_gap(tmp_path):
    import pytest
    from gui.agent_setting_bindings import register_page, prepare_commit
    from gui.cv_settings_tab import CVSettingsTab
    from settings_modules.agent_settings import AgentSettingError
    from settings_modules.settings_manager import SettingsManager

    manager = SettingsManager(str(tmp_path / "settings.json"))
    host = Host()
    host.settings_manager = manager
    host.cv_settings_tab = CVSettingsTab(manager)
    register_page(host, "cv_settings_tab", host.cv_settings_tab)
    prepare_commit(host, {"yolo.confidence_threshold": 0.5})
    assert host.cv_settings_tab.capture_settings_tab is None
    prepare_commit(host, {"capture.scope.window_hint": None})
    host.cv_settings_tab.select_settings_subpage("capture_settings_tab")
    with pytest.raises(AgentSettingError, match="ui_binding_unavailable"):
        prepare_commit(host, {"capture.scope.window_hint": None})
    host.cv_settings_tab.close()
    host.close()


def test_llm_role_catalog_and_profile_metadata_projection_do_not_read_secret_widget(
    tmp_path,
):
    from PySide6.QtCore import QSignalBlocker
    from gui.agent_setting_bindings import register_page, prepare_commit, sync_committed
    from gui.llm_settings_tab import LLMSettingsTab
    from settings_modules.settings_manager import SettingsManager

    manager = SettingsManager(str(tmp_path / "settings.json"))
    profiles = {
        name: {
            "label": name,
            "kind": "direct",
            "model": model,
            "api_base": None,
            "timeout_seconds": 60.0,
            "retry_count": 2,
            "enabled": True,
        }
        for name, model in (("p1", "m1"), ("p2", "m2"))
    }
    manager.set_setting("llm.profiles", profiles)
    manager.set_setting("llm.roles.cv.profile_id", "p1")
    manager.set_setting("llm.roles.cv.model_id", "m1")
    host = Host()
    host.settings_manager = manager
    host.llm_settings_tab = LLMSettingsTab(manager)
    page = host.llm_settings_tab
    register_page(host, "llm_settings_tab", page)
    patch = {"llm.roles.cv.profile_id": "p2", "llm.roles.cv.model_id": "m2"}
    prepare_commit(host, patch)
    for key, value in patch.items():
        manager.set_setting(key, value)
    sync_committed(host, patch)
    assert page.cv_task_model_combo.currentData()["profile_id"] == "p2"
    assert page.cv_task_model_combo.currentData()["model_id"] == "m2"
    page.profile_combo.setCurrentIndex(page.profile_combo.findData("p2"))
    selected = page.profile_combo.currentData()
    page.profile_api_key_edit.setText("private draft")

    def no_secret_read():
        raise AssertionError("projection accessed secret text")

    page.profile_api_key_edit.text = no_secret_read
    # Sparse owner payloads use canonical defaults for UI projection.
    profiles[selected] = {"label": "new label", "kind": "direct", "model": "m2"}
    prepare_commit(host, {"llm.profiles": profiles})
    manager.set_setting("llm.profiles", profiles)
    sync_committed(host, {"llm.profiles": profiles})
    assert page.profile_label_edit.text() == "new label"
    assert page.profile_api_key_edit.displayText()
    page.close()
    host.close()


def test_capture_scope_scalar_projection_preserves_manual_window_choice_lease(tmp_path):
    from gui.agent_setting_bindings import register_page, prepare_commit, sync_committed
    from gui.cv_settings_tab import CVSettingsTab
    from settings_modules.settings_manager import SettingsManager

    manager = SettingsManager(str(tmp_path / "settings.json"))
    host = Host()
    host.settings_manager = manager
    host.cv_settings_tab = CVSettingsTab(manager)
    register_page(host, "cv_settings_tab", host.cv_settings_tab)
    scope = host.cv_settings_tab.select_settings_subpage("capture_settings_tab").editor.capture_scope_settings
    draft = object()
    revision = (101, 202)
    scope._window_draft = draft
    scope._window_draft_revision = revision
    patch = {"capture.scope.window_capture_cursor": False}
    prepare_commit(host, patch)
    manager.set_setting(next(iter(patch)), False)
    sync_committed(host, patch)
    assert scope.window_cursor_checkbox.isChecked() is False
    assert scope._window_draft is draft and scope._window_draft_revision == revision
    host.cv_settings_tab.close()
    host.close()


def test_capture_timeline_projection_reads_separate_owner_store_and_preserves_form_draft(
    tmp_path, monkeypatch
):
    from PySide6.QtCore import QSignalBlocker
    from gui.agent_setting_bindings import (
        register_page,
        prepare_commit,
        sync_committed,
        control_target,
    )
    from gui.cv_settings_tab import CVSettingsTab
    from settings_modules.settings_manager import SettingsManager
    from screen_selector.cv.timeline import settings as owner

    monkeypatch.setattr(
        owner, "timeline_settings_path", lambda: tmp_path / "timeline.json"
    )
    manager = SettingsManager(str(tmp_path / "settings.json"))
    host = Host()
    host.settings_manager = manager
    host.cv_settings_tab = CVSettingsTab(manager)
    register_page(host, "cv_settings_tab", host.cv_settings_tab)
    editor = host.cv_settings_tab.select_settings_subpage("capture_settings_tab").editor
    with QSignalBlocker(editor.source_path_edit):
        editor.source_path_edit.setText("unsaved_source")
    editor.has_unsaved_changes = True
    refreshes = []
    editor._refresh_runtime_timeline_implementation = lambda: refreshes.append(True)
    patch = {"timeline_module.implementation": "legacy"}
    prepare_commit(host, patch)
    owner.update_timeline_settings(
        lambda current: {**current, "implementation": "legacy", "show_filmstrip": False}
    )
    sync_committed(host, patch)
    assert editor.timeline_legacy_chk.isChecked()
    assert (
        editor.timeline_settings.implementation == "legacy"
        and editor.timeline_settings.show_filmstrip is False
    )
    assert (
        editor.source_path_edit.text() == "unsaved_source"
        and editor.has_unsaved_changes
    )
    assert refreshes == [True]
    assert (
        control_target(host, "timeline_module.implementation")
        is editor.timeline_legacy_chk
    )
    host.cv_settings_tab.close()
    host.close()
