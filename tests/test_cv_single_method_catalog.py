from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QComboBox, QWidget

from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    MODE_KEY_ROLE,
    UI_MODE_SINGLE_METHOD,
    UI_MODE_NO_PROCESSING,
    UI_MODE_PIPELINE_LINEAR,
    get_current_algo_mode_key,
    populate_algo_mode_box,
    populate_single_method_box,
    set_current_algo_ui_mode,
)
from ui_common.combobox import clear_standard_combo_items, combo_item_enabled
from screen_selector.cv.panel.method_catalog import (
    available_single_method_entries,
    available_single_method_keys,
    refresh_single_method_catalog,
)


_APP = QApplication.instance() or QApplication([])


class _Settings:
    def __init__(self, app_mode: str) -> None:
        self.app_mode = app_mode

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        return self.app_mode if key == "cv.app_mode" else default


class _ParamsEditor:
    def __init__(self) -> None:
        self.mode = ""

    def set_mode(self, mode: str) -> None:
        self.mode = mode


def _panel(app_mode: str) -> QWidget:
    panel = QWidget()
    panel.mw = SimpleNamespace(settings_manager=_Settings(app_mode))
    panel.mode_box = QComboBox(panel)
    populate_algo_mode_box(panel, panel.mode_box)
    assert set_current_algo_ui_mode(
        panel,
        UI_MODE_SINGLE_METHOD,
        emit_signal=False,
    )
    panel.single_method_box = QComboBox(panel)
    populate_single_method_box(
        panel,
        panel.single_method_box,
        method_entries=available_single_method_entries(panel),
    )
    panel.method_params_editor = _ParamsEditor()
    return panel


def _method_keys(panel: QWidget) -> tuple[str, ...]:
    return tuple(
        str(panel.single_method_box.itemData(index, MODE_KEY_ROLE) or "")
        for index in range(panel.single_method_box.count())
        if panel.single_method_box.itemData(index, MODE_KEY_ROLE)
    )


def test_single_method_catalog_uses_active_cv_registry() -> None:
    general = _panel("general")
    gui = _panel("gui_automation")

    assert "Edges" in available_single_method_keys(general)
    assert "Color-KMeans" in available_single_method_keys(general)
    assert "Edges" in available_single_method_keys(gui)
    assert "Color-KMeans" in available_single_method_keys(gui)
    assert "Point-Region-Grow" in available_single_method_keys(gui)


def test_catalog_refresh_preserves_general_image_method_in_gui_automation() -> None:
    panel = _panel("gui_automation")
    stale_index = panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    assert stale_index >= 0
    panel.single_method_box.setCurrentIndex(stale_index)

    refresh_single_method_catalog(panel)

    assert "Edges" in _method_keys(panel)
    assert get_current_algo_mode_key(panel) == "Edges"
    assert panel.method_params_editor.mode == "Edges"


def test_empty_single_method_combo_is_invalid_instead_of_falling_back_to_edges() -> None:
    panel = _panel("industrial")
    # The panel wraps this model's items; a plain clear() would leave them stale.
    clear_standard_combo_items(panel.single_method_box)

    assert get_current_algo_mode_key(panel) == ALGO_MODE_INVALID


def test_catalog_refresh_does_not_reactivate_inactive_parameter_editor(qtbot) -> None:
    panel = _panel("general")
    qtbot.addWidget(panel)
    for mode in (UI_MODE_NO_PROCESSING, UI_MODE_PIPELINE_LINEAR):
        assert set_current_algo_ui_mode(panel, mode, emit_signal=False)
        panel.method_params_editor.mode = ""
        refresh_single_method_catalog(panel)
        assert panel.method_params_editor.mode == ""
        assert "Edges" in _method_keys(panel)
    assert set_current_algo_ui_mode(panel, UI_MODE_SINGLE_METHOD, emit_signal=False)
    refresh_single_method_catalog(panel)
    assert panel.method_params_editor.mode != ""


def test_catalog_refresh_keeps_unavailable_selected_method_as_blocker(monkeypatch) -> None:
    panel = _panel("industrial")
    selected = get_current_algo_mode_key(panel)
    panel.method_params_editor.mode = selected
    monkeypatch.setattr(
        "screen_selector.cv.panel.method_catalog.available_single_method_entries",
        lambda _panel: (),
    )

    refresh_single_method_catalog(panel)

    single_index = panel.mode_box.findData(UI_MODE_SINGLE_METHOD, MODE_KEY_ROLE)
    assert single_index >= 0
    assert combo_item_enabled(panel.mode_box, single_index)
    assert panel.mode_box.currentData(MODE_KEY_ROLE) == UI_MODE_SINGLE_METHOD
    assert get_current_algo_mode_key(panel) == selected
    assert not combo_item_enabled(panel.single_method_box, panel.single_method_box.currentIndex())
    assert panel.method_params_editor.mode == selected


def test_mode_switch_keeps_depth_choice_and_parameters_until_explicit_replacement():
    panel = _panel("general")
    panel.single_method_box.setCurrentIndex(panel.single_method_box.findData("Depth", MODE_KEY_ROLE))
    panel.method_params_editor.mode = "Depth"
    panel.mw.settings_manager.app_mode = "gui_automation"
    refresh_single_method_catalog(panel)
    assert get_current_algo_mode_key(panel) == "Depth"
    assert panel.method_params_editor.mode == "Depth"
    assert "Edges" in _method_keys(panel)
    panel.mw.settings_manager.app_mode = "general"
    refresh_single_method_catalog(panel)
    assert get_current_algo_mode_key(panel) == "Depth"
    assert combo_item_enabled(panel.single_method_box, panel.single_method_box.currentIndex())


def test_custom_methods_enable_single_mode_in_specialized_catalog() -> None:
    panel = _panel("industrial")

    refresh_single_method_catalog(panel)

    method_keys = _method_keys(panel)
    assert {"PythonCode", "AIRequest"}.issubset(method_keys)
    labels = {key: title for _, title, key in available_single_method_entries(panel)}
    assert labels["AIRequest"] == "Запрос к модели VLM"
    assert {"CodeBlock", "AgentBlock"}.isdisjoint(method_keys)
    single_index = panel.mode_box.findData(UI_MODE_SINGLE_METHOD, MODE_KEY_ROLE)
    assert combo_item_enabled(panel.mode_box, single_index)


def test_new_registry_ui_method_needs_no_secondary_allowlist(monkeypatch) -> None:
    descriptor = SimpleNamespace(
        category="experimental",
        display_name="Registered Experimental Method",
        supports_ui=True,
        pipeline_only=False,
    )
    method = SimpleNamespace(
        name="Experimental-Registered",
        display_name=descriptor.display_name,
        # Every registered operation has a step type; the plugin policy reads it.
        step_type="experimental_registered",
        get_descriptor=lambda: descriptor,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.method_catalog.get_all_methods",
        lambda *, cv_mode: [method],
    )
    panel = _panel("general")

    refresh_single_method_catalog(panel)

    assert _method_keys(panel) == ("Experimental-Registered",)


def test_catalog_pass_resolves_the_processing_policy_once_and_keeps_every_verdict(monkeypatch) -> None:
    """A pass over the operations reads the mode and the plugin policy once."""
    from screen_selector.cv import extension_policy
    from screen_selector.cv.methods.core.registry import get_all_methods
    from screen_selector.cv.panel.point_prompt_controls import _point_prompt_inventory

    for app_mode in ("general", "gui_automation", "industrial"):
        panel = _panel(app_mode)
        methods = tuple(get_all_methods(cv_mode=app_mode))
        per_operation = [extension_policy.allows_step(panel, method.step_type) for method in methods]
        admission = extension_policy.step_admission(panel)
        assert [admission(method.step_type) for method in methods] == per_operation

        expected_prompt_methods = tuple(
            method for method in methods
            if method.get_descriptor().supports_point_prompt
            and extension_policy.allows_step(panel, method.step_type)
            and "mask" in method.get_descriptor().output_kinds()
        )
        allowed_names = {method.name for method, allowed in zip(methods, per_operation) if allowed}

        resolved = []
        original = extension_policy.panel_policy
        with monkeypatch.context() as scope:
            scope.setattr(extension_policy, "panel_policy",
                          lambda target: (resolved.append(target), original(target))[1])
            entries = available_single_method_entries(panel)
            assert len(resolved) == 1, app_mode
            resolved.clear()
            mode, prompt_methods = _point_prompt_inventory(panel)
            assert len(resolved) == 1, app_mode

        registered = {key for _category, _label, key in entries if not key.startswith("custom-method:")}
        assert registered and registered <= allowed_names
        assert mode is not None and prompt_methods == expected_prompt_methods


def test_step_admission_rejects_every_step_without_a_processing_context(monkeypatch) -> None:
    from mode_plugins.catalog import PluginUnavailable
    from screen_selector.cv import extension_policy

    def unavailable(_panel):
        raise PluginUnavailable("processing_context_unavailable")

    monkeypatch.setattr(extension_policy, "panel_context", unavailable)
    panel = object()
    assert extension_policy.allows_step(panel, "edges") is False
    assert extension_policy.step_admission(panel)("edges") is False
