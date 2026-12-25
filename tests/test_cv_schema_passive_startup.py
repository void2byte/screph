"""Loading OCR/settings must not discover optional mode plugins."""
import json
from pathlib import Path
import subprocess
import sys


def test_fresh_ocr_and_settings_startup_does_not_discover_mode_plugins(tmp_path):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({"runtime_dependencies": {"components": {
        "ocr.neural.runtime": {"enabled": True, "selected_source": "custom",
                               "custom_path": sys.executable}}}}), encoding="utf-8")
    source = r'''
import json, sys
from mode_plugins import catalog
def forbidden():
    raise AssertionError("Settings/OCR startup must not discover mode plugins")
catalog.get_registry = forbidden
from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
from screen_selector.cv.methods.text_ocr.runner import run_text_ocr
from screen_selector.cv.methods.text_ocr.settings_access import neural_ocr_command_for_panel
from settings_modules.settings_manager import SettingsManager
from types import SimpleNamespace
settings = SettingsManager(sys.argv[1])
panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings))
assert neural_ocr_command_for_panel(panel) == [sys.executable]
assert TextOCRParams().backend == "rapidocr_ppocrv6_small"
assert settings.get_setting("cv.app_mode") == "general"
print("passive OCR/settings startup")
'''
    result = subprocess.run([sys.executable, "-B", "-c", source, str(settings_path)],
        cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "passive OCR/settings startup" in result.stdout


def test_missing_plugin_preserves_known_mode_preference_but_denies_execution(monkeypatch):
    from mode_plugins import catalog
    from screen_selector.cv.app_mode_profile import cv_app_mode_profile
    from screen_selector.cv.settings_schema import iter_cv_specs
    from settings_core import SettingsValidationError
    import pytest

    monkeypatch.setattr(catalog, "get_registry", lambda: catalog.PluginRegistry())
    spec = next(spec for spec in iter_cv_specs() if spec.key == "cv.app_mode")
    assert spec.choices == ("general", "gui_automation", "industrial", "uav")
    assert spec.validate("industrial") == "industrial"
    profile = cv_app_mode_profile("industrial")
    assert profile.mode.value == "industrial" and not profile.workflow_ready
    assert "mode_plugin_unavailable" in profile.blocked_reason
    for invalid in ("ground_robotics", "missing_mode"):
        with pytest.raises(SettingsValidationError):
            spec.validate(invalid)
