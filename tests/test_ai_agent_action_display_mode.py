"""Persisted presentation preferences never replace owner/approval authority."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QComboBox, QTabWidget, QVBoxLayout, QWidget

from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from ai_agent.settings_access import AIAgentSettingsAccess
from ai_agent.settings_tab import AIAgentSettingsTab
from settings_core import SettingsScope, SettingsValidationError
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_registry import build_settings_registry
from tests.test_ai_agent_action_presentation import _surface, _apply


KEY = "ai_agent.action_display_mode"


def test_presentation_preference_registered_persisted_validated_and_reset(tmp_path):
    spec = build_settings_registry().get(KEY)
    assert spec.owner == "ai_agent" and spec.scope == SettingsScope.USER
    assert spec.default == "optimized" and spec.choices == ("full", "optimized", "quiet", "show_all")
    with pytest.raises(SettingsValidationError):
        spec.validate("delegated")
    path = tmp_path / "settings.json"
    manager = SettingsManager(str(path))
    assert AIAgentSettingsAccess(manager).load().action_display_mode == "optimized"
    assert manager.set_setting(KEY, "quiet")
    restored = SettingsManager(str(path))
    assert AIAgentSettingsAccess(restored).action_display_mode() == "quiet"
    assert restored.reset_to_defaults()
    assert SettingsManager(str(path)).get_setting(KEY) == "optimized"


def test_stored_pre_split_value_reads_as_the_optimized_default(tmp_path):
    # Earlier versions stored the only visible mode in every configuration.
    manager = SettingsManager(str(tmp_path / "settings.json"))
    assert manager.set_setting(KEY, "show_all")
    assert AIAgentSettingsAccess(manager).action_display_mode() == "optimized"
    assert manager.set_setting(KEY, "full")
    assert AIAgentSettingsAccess(manager).action_display_mode() == "full"


def test_settings_control_keyboard_live_retranslation_and_reload(qtbot, tmp_path):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    tab = AIAgentSettingsTab(manager)
    qtbot.addWidget(tab)
    tab.settings_changed.connect(manager.update_settings)
    combo = tab.findChild(QComboBox, "agentActionDisplayMode")
    assert combo is tab.action_display_mode_combo
    assert [combo.itemData(index) for index in range(combo.count())] == ["full", "optimized", "quiet"]
    assert combo.currentData() == "optimized" and combo.accessibleName() and combo.toolTip()
    combo.setFocus()
    qtbot.keyClick(combo, Qt.Key.Key_Down)
    assert manager.get_setting(KEY) == "quiet"
    tab.retranslate_ui()
    assert combo.currentData() == "quiet"
    assert manager.reset_to_defaults()
    tab.load_config()
    assert combo.currentData() == "optimized"


def test_quiet_real_cv_mutation_once_without_reveal_or_animation(qtbot, monkeypatch):
    panel, _workspace, runtime, controller = _surface(qtbot)
    tabs = QTabWidget()
    qtbot.addWidget(tabs)
    other = QWidget(tabs)
    tabs.addTab(other, "Capture")
    tabs.addTab(panel, "Processing")
    panel.mw.capture_tabs = tabs
    runtime.settings_manager.set_setting(KEY, "quiet")
    monkeypatch.setattr(controller, "_reveal", lambda *_: pytest.fail("quiet reveal"))
    monkeypatch.setattr(controller.presenter, "present", lambda *_: pytest.fail("quiet animation"))
    _apply(runtime, controller)
    assert tabs.currentWidget() is other
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    assert not controller.active and controller.presenter.cursor is None
    assert not controller.defer_until_idle(lambda: pytest.fail("quiet should not wait"))


@pytest.mark.parametrize("when", ["layout", "active", "scheduled"])
def test_switch_to_quiet_releases_continuation_once_without_replaying(qtbot, when):
    panel, _workspace, runtime, controller = _surface(qtbot)
    seen, continued = [], []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))
    _apply(runtime, controller)
    assert controller.defer_until_idle(lambda: continued.append(True))
    if when == "active":
        qtbot.waitUntil(lambda: controller.presenter.active)
    elif when == "scheduled":
        controller.presenter.cancel()
        controller._pending_present = False
        controller._presentation_finished()
    runtime.settings_manager.set_setting(KEY, "quiet")
    controller.apply_settings()
    qtbot.waitUntil(lambda: bool(continued))
    assert continued == [True] and not controller.active
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    assert controller.presenter.cursor is None and controller.presenter.caption is None
    if when == "layout":
        assert not seen


def test_stop_then_mode_switch_does_not_revive_pending_continuation(qtbot):
    panel, _workspace, runtime, controller = _surface(qtbot)
    continued = []
    _apply(runtime, controller)
    assert controller.defer_until_idle(lambda: continued.append(True))
    controller.cancel()
    runtime.settings_manager.set_setting(KEY, "quiet")
    controller.apply_settings()
    drained = []
    QTimer.singleShot(0, lambda: drained.append(True))
    qtbot.waitUntil(lambda: bool(drained))
    assert not continued and not controller.active
    assert panel.method_params_editor.get_params()["threshold1"] == 40


def test_external_persisted_change_cancels_active_animation(qtbot):
    _panel, _workspace, runtime, controller = _surface(qtbot)
    continued = []
    _apply(runtime, controller)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert controller.defer_until_idle(lambda: continued.append(True))
    runtime.settings_manager.set_setting(KEY, "quiet")
    qtbot.waitUntil(lambda: bool(continued))
    assert continued == [True] and not controller.active


def test_canvas_receipt_targets_owner_view_and_quiet_skips_it(qtbot):
    panel, workspace, runtime, controller = _surface(qtbot)
    canvas = QWidget()
    qtbot.addWidget(canvas)
    QVBoxLayout(canvas).addWidget(QWidget(canvas))
    canvas.show()
    qtbot.waitExposed(canvas)
    workspace.runtime.action_router.adapters["selector_commands"] = SimpleNamespace(canvas=SimpleNamespace(view=canvas))
    seen, mutations = [], []
    controller.presenter.step_presented.connect(lambda _index, step: seen.append(step.resolve()))
    def apply():
        mutations.append(True)
        return ActionResult(ActionStatus.APPLIED, "canvas.rename_elements", "canvas")
    request = ActionRequest("canvas.rename_elements")
    controller.execute(request, apply)
    qtbot.waitUntil(lambda: bool(seen))
    assert seen == [canvas] and mutations == [True]
    runtime.settings_manager.set_setting(KEY, "quiet")
    controller.apply_settings()
    controller.execute(request, apply)
    assert seen == [canvas] and mutations == [True, True] and not controller.active
    runtime.settings_manager.set_setting(KEY, "full")
    controller.apply_settings()
    controller.execute(request, apply)
    qtbot.waitUntil(lambda: len(seen) == 2)
    assert seen == [canvas, canvas] and mutations == [True, True, True]
    controller.cancel()


def test_optimized_mode_shows_receipts_without_holding_the_task(qtbot):
    panel, _workspace, runtime, controller = _surface(qtbot, mode="optimized")
    interrupted = []
    controller.interrupted.connect(interrupted.append)
    _apply(runtime, controller)
    assert controller.active and controller.show_actions
    # The continuation is not held: the agent works while the receipt plays.
    assert not controller.defer_until_idle(lambda: pytest.fail("optimized must not wait"))
    qtbot.waitUntil(lambda: controller.presenter.active)
    _apply(runtime, controller, value=55)
    # The next applied action interrupts the unfinished presentation.
    assert interrupted == ["cv.apply_param_patch"]
    assert panel.method_params_editor.get_params()["threshold1"] == 55
    assert controller.active
    controller.cancel()


def test_switch_from_full_to_optimized_releases_the_held_task_and_keeps_showing(qtbot):
    _panel, _workspace, runtime, controller = _surface(qtbot, mode="full")
    continued = []
    _apply(runtime, controller)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert controller.defer_until_idle(lambda: continued.append(True))
    runtime.settings_manager.set_setting(KEY, "optimized")
    controller.apply_settings()
    qtbot.waitUntil(lambda: bool(continued))
    assert continued == [True] and controller.presenter.active
    controller.cancel()
