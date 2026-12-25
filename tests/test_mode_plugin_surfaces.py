"""Plugin visibility composes with owner eligibility and user's saved layout."""
import json
from types import SimpleNamespace

from mode_plugins.contract import describe_api
from mode_plugins.surfaces import apply_surface_policy
from screen_selector.cv.panel.panel_block import PanelBlock


def test_extension_overlay_preserves_user_preference_and_owner_availability(qtbot):
    block = PanelBlock("Diagnostics")
    qtbot.addWidget(block)
    block.show()
    block.set_display_mode("collapsed")
    panel = SimpleNamespace(diagnostics_section=block)
    signals = []
    block.displayModeChanged.connect(signals.append)
    apply_surface_policy(panel, {"cv.diagnostics"})
    assert block.isHidden()
    assert block.display_mode() == "collapsed"
    block.set_available(True)
    assert block.isHidden()
    apply_surface_policy(panel, set())
    assert not block.isHidden()
    assert block.display_mode() == "collapsed"
    assert signals == []
    block.set_available(False)
    apply_surface_policy(panel, {"cv.diagnostics"})
    apply_surface_policy(panel, set())
    assert block.isHidden()
    block.set_available(True)
    block.set_display_mode("hidden")
    apply_surface_policy(panel, set())
    assert block.isHidden()


def test_contract_is_serializable_detached_and_lists_public_ports():
    contract = describe_api()
    json.dumps(contract, allow_nan=False)
    assert "cv.diagnostics" in contract["hidden_surfaces"]
    assert "cv.result_actions" in contract["hidden_surfaces"]
    assert set(contract["services"]) == {"selector.authoring", "cv.authoring", "cv.results", "project.target",
                                         "plugin.preferences"}
    contract["services"].clear()
    assert describe_api()["services"]


def test_result_actions_overlay_preserves_controls_availability_and_settings(qtbot, monkeypatch):
    from copy import deepcopy
    from tests.test_mode_plugin_panel import _real_panel, _shutdown_real_panel
    parent, panel, _snapshot = _real_panel(qtbot, monkeypatch, "default")
    try:
        block = panel.result_actions_section
        group = panel.actions_group
        controls = (panel.save_to_results_btn, panel.add_btn, panel.add_mode_box)
        before = deepcopy(parent.settings_manager.values)
        assert group.parentWidget().isAncestorOf(panel.add_btn)
        assert block.is_available() and not block.isHidden()
        panel.add_btn.setEnabled(False)
        apply_surface_policy(panel, {"cv.result_actions"})
        assert block.isHidden() and not group.isVisible()
        assert controls == (panel.save_to_results_btn, panel.add_btn, panel.add_mode_box)
        # Owner changes availability while hidden; overlay removal respects it.
        group.hide()
        apply_surface_policy(panel, set())
        assert block.isHidden() and not block.is_available()
        group.show()
        assert not block.isHidden() and block.is_available()
        assert not panel.add_btn.isEnabled()
        assert parent.settings_manager.values == before
        assert block not in panel.layout_controller.blocks.values()
    finally:
        _shutdown_real_panel(panel, qtbot)
