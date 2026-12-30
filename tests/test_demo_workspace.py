import json

import pytest

from application_test_lab.controller import prepare_demo_workspace


def test_demo_workspace_marker_is_created_only_for_empty_directory(tmp_path):
    prepare_demo_workspace(tmp_path, ("demo.guided-tour",), config_root=tmp_path.parent / "config")
    marker = tmp_path / ".screph-tour-workspace.json"
    payload = json.loads(marker.read_text(encoding="utf-8"))
    assert payload["format"] == "screph.tour-workspace.v1"
    assert payload["workspace"] == str(tmp_path.resolve())
    assert payload["config"] == str((tmp_path.parent / "config").resolve())
    assert payload["personal_config_imported"] is False
    prepare_demo_workspace(tmp_path, ("demo.guided-tour",), config_root=tmp_path.parent / "config")


def test_demo_workspace_rejects_unmarked_nonempty_directory(tmp_path):
    (tmp_path / "ordinary-project.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="fresh managed workspace"):
        prepare_demo_workspace(tmp_path, ("demo.guided-tour",), config_root=tmp_path.parent / "config")


def test_demo_workspace_rejects_marker_for_another_directory(tmp_path):
    (tmp_path / ".screph-tour-workspace.json").write_text(json.dumps({
        "format": "screph.tour-workspace.v1", "workspace": str(tmp_path / "other")
    }), encoding="utf-8")
    with pytest.raises(RuntimeError, match="belongs to another directory"):
        prepare_demo_workspace(tmp_path, ("demo.guided-tour",), config_root=tmp_path.parent / "config")


@pytest.mark.parametrize("payload", [[], {"format": "screph.tour-workspace.v1"}])
def test_demo_workspace_rejects_malformed_marker(tmp_path, payload):
    (tmp_path / ".screph-tour-workspace.json").write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(RuntimeError, match="belongs to another directory"):
        prepare_demo_workspace(tmp_path, ("demo.guided-tour",), config_root=tmp_path.parent / "config")


def test_non_demo_plans_do_not_mark_workspace(tmp_path):
    (tmp_path / "ordinary-project.json").write_text("{}", encoding="utf-8")
    prepare_demo_workspace(tmp_path, ("canvas.creation",), config_root=tmp_path.parent / "config")
    assert not (tmp_path / ".screph-tour-workspace.json").exists()
