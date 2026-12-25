from __future__ import annotations

from ui_common import notifications

import json
from types import SimpleNamespace

import pytest

from screen_selector.cv.pipeline import artifact_repository as repository_module
from screen_selector.cv.pipeline.artifact_repository import (
    NAMED_PIPELINE_LIBRARY_ROLE,
    NamedPipelineIntegrityError,
    NamedPipelineRepository,
    NamedPipelineRepositoryError,
)
from screen_selector.cv.pipeline.models import PipelineSpec, new_step
from screen_selector.cv.pipeline.ui import editor_presets


def _pipeline() -> PipelineSpec:
    return PipelineSpec(steps=[new_step("canny")])


def test_named_pipeline_repository_round_trip(tmp_path):
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    pipeline = _pipeline()

    repository.save("Reusable flow", pipeline)

    manifest = json.loads(
        repository.manifest_path.read_text(encoding="utf-8")
    )
    restored = repository.load("Reusable flow")
    assert manifest["json_role"] == NAMED_PIPELINE_LIBRARY_ROLE
    assert repository.list_names() == ("Reusable flow",)
    assert restored.spec_id == pipeline.spec_id


def test_named_pipeline_write_failure_preserves_previous_manifest(
    tmp_path,
    monkeypatch,
):
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    repository.save("Stable", _pipeline())
    manifest_before = repository.manifest_path.read_bytes()
    changed = _pipeline()
    changed.steps[0].params["threshold1"] = 27

    monkeypatch.setattr(
        repository_module,
        "_write_json_atomic",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            OSError("injected manifest publication failure")
        ),
    )

    with pytest.raises(OSError, match="publication failure"):
        repository.save("Stable", changed)

    assert repository.manifest_path.read_bytes() == manifest_before
    assert repository.load("Stable").steps[0].params["threshold1"] == 50


def test_named_pipeline_repository_rejects_invalid_embedded_spec(tmp_path):
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    repository.save("Tamper check", _pipeline())
    payload = json.loads(
        repository.manifest_path.read_text(encoding="utf-8")
    )
    payload["artifacts"][0]["spec"]["json_role"] = "foreign"
    repository.manifest_path.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    with pytest.raises(NamedPipelineIntegrityError, match="spec is invalid"):
        repository.load("Tamper check")


def test_named_pipeline_repository_normalizes_manifest_names(tmp_path):
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    repository.save("A B", _pipeline())
    payload = json.loads(
        repository.manifest_path.read_text(encoding="utf-8")
    )
    payload["artifacts"][0]["name"] = "  A   B  "
    repository.manifest_path.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    assert repository.list_names() == ("A B",)
    assert repository.load("A B").steps[0].type == "canny"


def test_named_pipeline_delete_does_not_reappear(tmp_path):
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    repository.save("Delete me", _pipeline())

    assert repository.delete("Delete me") is True
    assert repository.list_names() == ()
    with pytest.raises(NamedPipelineRepositoryError, match="not found"):
        repository.load("Delete me")


def test_corrupt_named_library_does_not_disable_local_editor(tmp_path):
    repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    repository.root.mkdir(parents=True)
    repository.manifest_path.write_text(
        json.dumps({"json_role": "foreign", "artifacts": []}),
        encoding="utf-8",
    )

    class _Combo:
        def __init__(self):
            self.items = []

        def blockSignals(self, _blocked):
            pass

        def clear(self):
            self.items.clear()

        def addItem(self, label, data=None):
            self.items.append((label, data))

    editor = SimpleNamespace(
        _panel=SimpleNamespace(
            pipeline_artifact_repository=repository,
            mw=SimpleNamespace(settings_manager=None),
        ),
        preset_box=_Combo(),
        get_spec=_pipeline,
    )

    editor_presets.reload_presets(editor)

    assert editor._named_pipeline_library_error
    assert editor.preset_box.items[-1][1] == {"library_error": True}
    assert editor.get_spec().steps[0].type == "canny"


@pytest.mark.parametrize("operation", ["apply", "save", "delete"])
def test_named_pipeline_ui_operation_error_is_visible_and_non_mutating(
    monkeypatch,
    operation,
):
    shown = []
    mutations = []
    editor = SimpleNamespace(
        _panel=SimpleNamespace(),
        get_spec=_pipeline,
        import_spec=lambda *_args, **_kwargs: mutations.append("apply"),
        set_spec=lambda *_args, **_kwargs: mutations.append("apply"),
        preset_box=SimpleNamespace(
            currentData=lambda: {"name": "Broken", "builtin": False}
        ),
    )
    monkeypatch.setattr(
        editor_presets,
        "_show_library_error",
        lambda _editor, error: shown.append(str(error)),
    )

    if operation == "apply":
        monkeypatch.setattr(
            editor_presets,
            "load_user_pipeline_presets",
            lambda _panel: (_ for _ in ()).throw(OSError("read failed")),
        )
        editor_presets.apply_preset_data(
            editor,
            {"name": "Broken", "builtin": False},
        )
    elif operation == "save":
        monkeypatch.setattr(
            editor_presets.QInputDialog,
            "getText",
            lambda *_args, **_kwargs: ("Broken", True),
        )
        monkeypatch.setattr(
            editor_presets,
            "load_user_pipeline_presets",
            lambda _panel: (_ for _ in ()).throw(OSError("read failed")),
        )
        editor_presets.save_current_preset(editor)
    else:
        monkeypatch.setattr(
            editor_presets.QMessageBox,
            "question",
            lambda *_args, **_kwargs: (
                editor_presets.QMessageBox.StandardButton.Yes
            ),
        )
        monkeypatch.setattr(
            editor_presets,
            "delete_user_pipeline_preset",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                OSError("delete failed")
            ),
        )
        editor_presets.delete_selected_preset(editor)

    assert shown and "failed" in shown[0]
    assert mutations == []


def test_named_pipeline_mode_mismatch_is_hidden_and_cannot_apply(monkeypatch):
    class _Combo:
        def __init__(self):
            self.items = []

        def blockSignals(self, _blocked):
            pass

        def clear(self):
            self.items.clear()

        def addItem(self, label, data=None):
            self.items.append((label, data))

    industrial = PipelineSpec(cv_mode="industrial", steps=[new_step("canny")])
    applied = []
    warnings = []
    editor = SimpleNamespace(
        _panel=SimpleNamespace(),
        preset_box=_Combo(),
        get_spec=_pipeline,
        import_spec=lambda *_args, **_kwargs: applied.append(True),
    )
    monkeypatch.setattr(
        editor_presets,
        "load_user_pipeline_presets",
        lambda _panel: {"Industrial": industrial},
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda *_args, **_kwargs: warnings.append(True),
    )

    editor_presets.reload_presets(editor)
    editor_presets.apply_preset_data(
        editor,
        {"name": "Industrial", "builtin": False},
    )

    assert all(label != "Industrial" for label, _data in editor.preset_box.items)
    assert applied == []
    assert warnings == [True]
