"""Installed CDK authoring does not need repository sources, pip or execution."""
from pathlib import Path
import json
import re
import pytest

from application_plugins import authoring
from application_plugins.manifest import read_manifest

needs_cdk_archive = pytest.mark.skipif(
    not (Path(__file__).parents[1] / "application_plugins/resources/screph-cdk-v1.zip").is_file(),
    reason="the CDK archive is not built; run scripts/dev/export_screph_cdk.py")


@needs_cdk_archive
@pytest.mark.parametrize("host,slot", [
    ("code", "code.panel"), ("application", "application.workspace"),
    ("workspace", "workspace.panel"), ("mode", "cv.workspace")])
def test_prepare_with_actual_bundled_cdk_is_new_external_and_unconnected(tmp_path, monkeypatch, host, slot):
    monkeypatch.setattr(authoring, "default_plugins_root", lambda: tmp_path / "personal")
    receipt = authoring.prepare_authoring(plugin_id="my-example", title="Пример", objective="Добавить собственную панель", host=host)
    root = Path(receipt["path"])
    assert receipt == {"path": str(root), "state": "prepared", "code_task": "UI_TASK.md",
                       "cdk_root": str(root / "cdk"), "connected": False}
    assert (root / "cdk" / "START_HERE.md").is_file()
    assert (root / "cdk" / "contract.json").is_file()
    assert (root / "cdk" / "screph-cdk-v1.zip").is_file()
    assert read_manifest(root).entry_points == {host: "plugin_src.plugin:plugin"}
    assert slot in (root / "plugin_src" / "plugin.py").read_text(encoding="utf-8")
    assert "Добавить собственную панель" in (root / "UI_TASK.md").read_text(encoding="utf-8")
    assert "owner_spi" in (root / "AGENTS.md").read_text(encoding="utf-8")
    original = (root / "UI_TASK.md").read_bytes()
    with pytest.raises(FileExistsError):
        authoring.prepare_authoring(plugin_id="my-example", title="Other", objective="Other")
    assert (root / "UI_TASK.md").read_bytes() == original


def test_missing_bundle_rolls_back_only_new_workspace(tmp_path, monkeypatch):
    base = tmp_path / "personal"
    base.mkdir()
    existing = base / "existing"
    existing.mkdir()
    marker = existing / "keep.txt"
    marker.write_text("keep")
    monkeypatch.setattr(authoring, "default_plugins_root", lambda: base)
    def unavailable(destination):
        destination.mkdir()
        raise FileNotFoundError("screph-cdk-v1.zip")
    monkeypatch.setattr(authoring.cdk, "export_for_agent", unavailable)
    with pytest.raises(FileNotFoundError, match="screph-cdk"):
        authoring.prepare_authoring(plugin_id="new", title="New", objective="Task")
    assert not (base / "new").exists()
    assert marker.read_text() == "keep"


def test_mode_template_uses_actual_engine_domain():
    assert 'mode="gui_automation"' in authoring._template("my-mode", "Title", "mode")


def test_open_uses_owned_draft_receipt_without_submit_or_backend_change(monkeypatch):
    import ide_interaction.codegen as codegen
    calls = []
    def stage(root, message, settings_manager=None):
        calls.append((root, message, settings_manager))
        return {"opened": False, "task_submitted": False, "task_kind": "code"}
    monkeypatch.setattr(codegen, "open_codegen_plugin_task", stage)
    result = authoring.open_authoring_draft({"path": "C:/personal/example", "message": "Task"}, settings_manager="settings")
    assert result["opened"] is False and result["task_submitted"] is False
    assert calls == [("C:/personal/example", "Task", "settings")]


@needs_cdk_archive
@pytest.mark.parametrize("supplied,locale,prefix", [
    ("ru_RU", "ru-RU", "Прочитайте AGENTS.md и UI_TASK.md.\n\n"),
    ("ru-RU", "ru-RU", "Прочитайте AGENTS.md и UI_TASK.md.\n\n"),
    ("en_US", "en-US", "Read AGENTS.md and UI_TASK.md.\n\n"),
    ("en-US", "en-US", "Read AGENTS.md and UI_TASK.md.\n\n"),
    ("zh_CN", "zh-CN", "阅读 AGENTS.md 和 UI_TASK.md。\n\n"),
    ("zh-CN", "zh-CN", "阅读 AGENTS.md 和 UI_TASK.md。\n\n"),
])
def test_locale_scaffold_reopens_exact_localized_draft(tmp_path, monkeypatch, supplied, locale, prefix):
    monkeypatch.setattr(authoring, "default_plugins_root", lambda: tmp_path)
    receipt = authoring.prepare_authoring(plugin_id="local-example", title="Example",
                                         objective="Create a panel", locale=supplied)
    root = Path(receipt["path"])
    assert json.loads((root / "authoring.json").read_text()) == {
        "format": "screph.plugin-authoring.v1", "locale": locale}
    task = (root / "UI_TASK.md").read_text(encoding="utf-8")
    assert authoring.authoring_draft(root) == {"path": str(root), "message": prefix + task}
    assert receipt["connected"] is False
    for name in ("README.md", "AGENTS.md", "UI_TASK.md", "CDK_GUIDE.md"):
        content = (root / name).read_text(encoding="utf-8")
        if locale != "ru-RU":
            assert not re.search(r"[\u0400-\u04ff]", content)
    guide = (root / "CDK_GUIDE.md").read_text(encoding="utf-8")
    for contract in ("host.describe()", "owner_spi", "proposed", "PluginHandle", "settings.main",
                     "revision", "busy", "cdk/contract.json", "cdk/DATA_ACCESS_MAP.json"):
        assert contract in guide
    for link in re.findall(r"\]\(([^)]+)\)", guide):
        assert (root / link).is_file(), link
    # No task dispatch, plugin import or connection happens while reopening a draft.
    (root / "plugin_src" / "plugin.py").write_text("raise AssertionError('must not import')")
    (root / "UI_TASK.md").unlink()
    assert authoring.authoring_draft(root)["message"] == authoring.draft_text(locale)


@pytest.mark.parametrize("locale", [None, [], {}, "en", "EN-US", "../en-US", "en-US" * 1000])
def test_invalid_locale_rejected_before_workspace_creation(tmp_path, monkeypatch, locale):
    monkeypatch.setattr(authoring, "default_plugins_root", lambda: tmp_path / "personal")
    with pytest.raises(ValueError, match="plugin_authoring_locale_invalid"):
        authoring.prepare_authoring(plugin_id="example", title="Example", objective="Task", locale=locale)
    assert not (tmp_path / "personal").exists()


@needs_cdk_archive
@pytest.mark.parametrize("raw,error", [
    ('[]', "plugin_authoring_metadata_invalid"),
    ('{"format":"other","locale":"en-US"}', "plugin_authoring_metadata_invalid"),
    ('{"format":"screph.plugin-authoring.v1","locale":"en-US","other":1}', "plugin_authoring_metadata_invalid"),
    ('{"format":"screph.plugin-authoring.v1","locale":"en-US","locale":"ru-RU"}', "plugin_authoring_metadata_invalid"),
    ('{"format":"screph.plugin-authoring.v1","locale":[]}', "plugin_authoring_locale_invalid"),
    (' ' * 1025, "plugin_authoring_metadata_too_large"),
])
def test_draft_metadata_is_bounded_and_validated(tmp_path, monkeypatch, raw, error):
    monkeypatch.setattr(authoring, "default_plugins_root", lambda: tmp_path)
    receipt = authoring.prepare_authoring(plugin_id="example", title="Example", objective="Task")
    root = Path(receipt["path"])
    (root / "authoring.json").write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        authoring.authoring_draft(root)


@needs_cdk_archive
def test_missing_metadata_preserves_original_russian_draft(tmp_path, monkeypatch):
    monkeypatch.setattr(authoring, "default_plugins_root", lambda: tmp_path)
    receipt = authoring.prepare_authoring(plugin_id="example", title="Example", objective="Task")
    root = Path(receipt["path"])
    (root / "authoring.json").unlink()
    assert authoring.authoring_draft(root)["message"] == (
        "Прочитайте AGENTS.md и UI_TASK.md.\n\n" + (root / "UI_TASK.md").read_text(encoding="utf-8"))
