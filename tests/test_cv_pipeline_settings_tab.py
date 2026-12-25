from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from PySide6.QtWidgets import QApplication


_MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "gui"
    / "cv_settings_tabs"
    / "pipeline_settings_tab.py"
)
_SPEC = spec_from_file_location("test_pipeline_settings_tab_module", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
PipelineMethodFlowSettingsTab = _MODULE.PipelineMethodFlowSettingsTab


_APP = QApplication.instance() or QApplication([])


class _SettingsManagerStub:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def get_setting(self, key, default=None, expected_type=None):
        return self.data.get(key, default)

    def set_setting(self, key, value):
        self.data[key] = value


def test_pipeline_settings_tab_does_not_duplicate_runtime_auto_update_control():
    settings = _SettingsManagerStub()

    tab = PipelineMethodFlowSettingsTab(settings)

    assert not hasattr(tab, "linear_pipeline_auto_update_chk")


def test_pipeline_settings_tab_uses_base_tab_settings_manager_boundary():
    source = _MODULE_PATH.read_text(encoding="utf-8")

    assert "get_translation_manager(settings_manager)" not in source
    assert "super().__init__(parent, settings_manager=settings_manager)" in source


def test_language_change_preserves_graph_settings_and_widgets(qtbot, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtTest import QSignalSpy

    settings = _SettingsManagerStub()
    tab = PipelineMethodFlowSettingsTab(settings)
    qtbot.addWidget(tab)
    width_control = tab.workspace_width_spin
    width_control.setValue(820)
    tab.show_edge_labels_chk.setChecked(False)
    before = dict(settings.data)
    changed = QSignalSpy(tab.settings_changed)
    monkeypatch.setattr(
        PipelineMethodFlowSettingsTab, "tr", lambda self, source: "test: " + source
    )

    QApplication.sendEvent(tab, QEvent(QEvent.Type.LanguageChange))

    assert tab.workspace_width_spin is width_control
    assert width_control.value() == 820
    assert not tab.show_edge_labels_chk.isChecked()
    assert settings.data == before
    assert changed.count() == 0
    assert tab.intro_label.text().startswith("test: ")
    assert tab.show_edge_labels_chk.text().startswith("test: ")
    assert tab._form_labels[tab.workspace_width_spin].text().startswith("test: ")
    # A checkbox row carries no second caption repeating the checkbox text.
    assert tab.show_edge_labels_chk not in tab._form_labels
    assert tab._section_headings[0].title().startswith("test: ")
