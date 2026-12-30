from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction import code_interaction
from ide_interaction.code_mode_settings import load_code_mode
from ide_interaction.launcher_settings import (
    load_bridge_extension_consent,
    load_launcher_workspace,
    load_pearai_launcher_settings,
)
from ide_interaction.settings_access import IDE_SETTINGS, IdeInteractionSettingsPayload
from ide_interaction.settings_schema import IDE_INTERACTION_USER_DEFAULTS
from ide_interaction.window_commander.settings_access import WindowCommanderSettingsPayload
from settings_core import SettingsValidationError, get_settings_issue_reporter


@pytest.fixture
def reporter():
    issues = get_settings_issue_reporter()
    issues.clear()
    yield issues
    issues.clear()


class Store:
    def __init__(self, path, key):
        self.settings_path = path
        self.key = key
        self.calls = []
        self.broken = True
        self.value = None

    def get_setting(self, key, default, expected_type=None):
        self.calls.append((key, expected_type))
        if key != self.key:
            return default
        if not self.broken:
            return self.value
        if expected_type is None:
            return 42
        if isinstance(default, dict):
            default["copy_categories"].append("images")
        raise TypeError("conversion inside backend")


@pytest.mark.parametrize(("key", "store_name", "read"), [
    ("code.mode", "CodeModeSettings", load_code_mode),
    ("pearai.workspace", "CodeToolLauncherSettings",
     lambda sm: load_pearai_launcher_settings(sm).workspace_text),
    ("agent_handoff.project_file_policy", "IdeInteractionSettingsAccess",
     lambda sm: IdeInteractionSettingsPayload.load(sm).project_file_policy),
    ("window_commander.char_delay", "WindowCommanderSettings",
     lambda sm: WindowCommanderSettingsPayload.load(sm).char_delay),
])
def test_typed_read_does_not_retry_or_mutate_schema_default(tmp_path, reporter, key, store_name, read):
    namespace, name = key.split(".")
    default = IDE_INTERACTION_USER_DEFAULTS[namespace][name]
    store = Store(tmp_path / "settings.json", key)
    assert read(store) == default
    assert [t for k, t in store.calls if k == key] == [type(default)]
    issue, = reporter.issues()
    assert (issue.store, issue.key, issue.path) == (store_name, key, str(store.settings_path))
    assert issue.reason == "default_fallback"
    assert "conversion inside backend" in issue.details
    assert issue.fallback_value == default
    if isinstance(default, dict):
        read(store)["copy_categories"].append("guides")
        assert default == issue.fallback_value == {"copy_categories": []}


def test_diagnostics_follow_store_path_recovery_and_reporter_reset(tmp_path, reporter):
    one = Store(tmp_path / "one.json", "code.mode")
    other = Store(one.settings_path, "code.mode")
    for store in (one, one, other):
        load_code_mode(store)
    one.settings_path = tmp_path / "two.json"
    load_code_mode(one)
    assert [Path(i.path).name for i in reporter.issues()] == ["one.json", "one.json", "two.json"]
    one.broken = False
    one.value = "codex_vscode"
    assert load_code_mode(one) == "codex_vscode"
    one.broken = True
    load_code_mode(one)
    assert len(reporter.issues()) == 4
    reporter.clear()
    load_code_mode(one)
    assert len(reporter.issues()) == 1


def test_unavailable_mode_cannot_switch_the_active_editor(tmp_path, reporter, monkeypatch):
    store = Store(tmp_path / "code.json", "code.mode")
    manager = code_interaction.CodeInteractionManager(store)
    current = SimpleNamespace(mode="codex_vscode", display_name="Current")
    manager._backend = current
    monkeypatch.setattr(code_interaction, "create_backend", lambda *_: pytest.fail("unexpected switch"))
    assert manager.get_backend() is None
    assert manager.get_display_name() == ""
    assert store.calls == [("code.mode", str)] * 2
    assert [i.reason for i in reporter.issues()] == ["read_failed"]
    store.broken = False
    store.value = current.mode
    assert manager.get_backend() is current


@pytest.mark.parametrize("namespace", ["pearai", "codex_vscode"])
def test_launch_fails_before_installing_bridge_or_starting_editor(tmp_path, reporter, monkeypatch, namespace):
    from ide_interaction.pearai import pearai_launcher as pear
    from ide_interaction.codex_vscode import codex_vscode_launcher as codex

    store = Store(tmp_path / "launch.json", f"{namespace}.workspace")
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected editor side effect")

    monkeypatch.setattr(pear, "_ensure_screph_bridge_installed", unexpected)
    monkeypatch.setattr(codex, "_ensure_codex_bridge_installed", unexpected)
    cls = pear.PearAIInteraction if namespace == "pearai" else codex.CodexVSCodeInteraction
    assert cls(settings_manager=store).open() is False
    assert store.calls.count((store.key, str)) == 1
    store.calls.clear()
    with pytest.raises(TypeError, match="conversion inside backend"):
        load_launcher_workspace(store, namespace)
    assert store.calls == [(store.key, str)]


def test_invalid_consent_and_read_failure_have_separate_diagnostics(tmp_path, reporter):
    store = Store(tmp_path / "launch.json", "pearai.bridge_extension_consent")
    store.broken = False
    store.value = "unexpected"
    for _ in range(2):
        assert load_bridge_extension_consent(store, "pearai") == ""
    store.broken = True
    assert load_bridge_extension_consent(store, "pearai") == ""
    assert [i.path for i in reporter.issues()] == [str(store.settings_path)] * 2
    assert "conversion inside backend" in reporter.issues()[-1].details


def test_rejected_provider_value_propagates_even_for_display(reporter):
    def rejected(*args, **kwargs):
        raise SettingsValidationError("provider rejected synthetic secret")

    with pytest.raises(SettingsValidationError):
        IDE_SETTINGS.load(SimpleNamespace(get_setting=rejected), key="code.mode", context="display")
    assert [issue.reason for issue in reporter.issues()] == ["read_failed"]
    assert "synthetic secret" not in repr(reporter.issues())
