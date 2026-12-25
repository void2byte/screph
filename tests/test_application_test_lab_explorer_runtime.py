"""No model dispatch without an explicit, verified disposable CV runtime."""

from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.explorer_items_runtime import (
    probe_cv_python, require_disposable_settings, select_verified_cv_python)


class Settings:
    def __init__(self, path):
        self.settings_path = path
        from runtime.dependencies.manifest import default_runtime_dependency_manifest
        self.values = {"runtime_dependencies.components": default_runtime_dependency_manifest().default_component_settings()}

    def get_setting(self, key, default=None, **_):
        return deepcopy(self.values.get(key, default))

    def set_setting(self, key, value, **_):
        from settings_modules.settings_registry import build_settings_registry
        build_settings_registry().get(key).validate(value)
        self.values[key] = deepcopy(value)
        return True


@pytest.fixture
def execution(tmp_path, monkeypatch, qapp):
    config = tmp_path / "config"
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(config))
    old_mode = qapp.property("screph.test_mode")
    qapp.setProperty("screph.test_mode", True)
    settings = Settings(config / "settings_modules/settings.json")
    cleanup = ExitStack()
    def preserve(key, value):
        old = settings.get_setting(key)
        cleanup.callback(settings.set_setting, key, old)
        settings.set_setting(key, value)
    ex = SimpleNamespace(selector=SimpleNamespace(settings_manager=settings),
        panel=SimpleNamespace(mw=SimpleNamespace(settings_manager=settings)),
        context=SimpleNamespace(model_budget=object()), preserve_setting=preserve, cleanup=cleanup)
    yield ex
    cleanup.close()
    qapp.setProperty("screph.test_mode", old_mode)


def test_real_import_probe_then_owner_selection_and_restore(execution, tmp_path):
    settings = execution.selector.settings_manager
    before = settings.get_setting("runtime_dependencies.components")
    probe = probe_cv_python(Path(sys.executable), tmp_path / "probe")
    assert probe["status"] == "passed" and probe["owned_process_stopped"]
    receipt = select_verified_cv_python(execution, probe)
    selected = settings.get_setting("runtime_dependencies.components")["cv.runtime"]
    assert selected["selected_source"] == "custom" and selected["enabled"]
    assert receipt["owner_python_executable"] == str(Path(sys.executable).resolve())
    script = settings.get_setting("runtime_dependencies.components")["script.runtime"]
    assert script["enabled"] and script["selected_source"] == "custom"
    assert Path(script["custom_path"]).resolve() == Path(sys.executable).resolve()
    execution.cleanup.close()
    assert settings.get_setting("runtime_dependencies.components") == before


@pytest.mark.parametrize("case", ["no_config", "not_test", "foreign_settings", "no_path", "no_budget"])
def test_isolation_failure_prevents_runtime_setting_mutation(execution, monkeypatch, qapp, tmp_path, case):
    before = execution.selector.settings_manager.get_setting("runtime_dependencies.components")
    if case == "no_config":
        monkeypatch.delenv("SCREPH_CONFIG_DIR")
    elif case == "not_test":
        qapp.setProperty("screph.test_mode", False)
    elif case == "foreign_settings":
        execution.selector.settings_manager.settings_path = tmp_path / "personal/settings.json"
    elif case == "no_path":
        execution.selector.settings_manager.settings_path = None
    else:
        execution.context = SimpleNamespace()
    with pytest.raises(PrerequisiteUnavailable, match="no model request"):
        require_disposable_settings(execution)
    assert execution.selector.settings_manager.get_setting("runtime_dependencies.components") == before


def test_missing_or_cancelled_probe_cannot_select_runtime(tmp_path):
    with pytest.raises(PrerequisiteUnavailable, match="unavailable"):
        probe_cv_python(tmp_path / "missing.exe", tmp_path / "missing-output")
    with pytest.raises(PrerequisiteUnavailable, match="cancelled"):
        probe_cv_python(sys.executable, tmp_path / "cancelled", should_stop=lambda: True)


def test_owner_mismatch_is_rejected_and_prior_policy_restores(execution, monkeypatch):
    from screen_selector.cv.programmable import runtime_selection
    settings = execution.selector.settings_manager
    before = settings.get_setting("runtime_dependencies.components")
    monkeypatch.setattr(runtime_selection, "selected_cv_python", lambda **_: "C:/wrong/python.exe")
    with pytest.raises(PrerequisiteUnavailable, match="did not select"):
        select_verified_cv_python(execution, {"python_executable": str(Path(sys.executable).resolve())})
    execution.cleanup.close()
    assert settings.get_setting("runtime_dependencies.components") == before
