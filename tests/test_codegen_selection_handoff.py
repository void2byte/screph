from __future__ import annotations

from pathlib import Path

from ide_interaction.codegen import from_savearea_to_codegen as module


class _Backend:
    def __init__(self, request_path: Path):
        self.request_path = request_path
        self.calls: list[dict] = []

    def send_selection_request_v2(self, **kwargs):
        self.calls.append(dict(kwargs))
        return self.request_path


def test_codegen_selection_wrapper_forwards_the_typed_boundary(
    monkeypatch,
    tmp_path,
):
    backend = _Backend(tmp_path / "request.json")
    expected_settings_manager = object()

    def fake_create_codegen_backend(*, settings_manager):
        assert settings_manager is expected_settings_manager
        return backend

    monkeypatch.setattr(
        module,
        "create_codegen_backend",
        fake_create_codegen_backend,
    )
    sender = module.SaveAreaToScrephCode(expected_settings_manager)

    resource = object()
    success = sender.send_selection_v2(
        canonical_project_path=tmp_path / "project.json",
        workspace=tmp_path,
        task_context={"selection_id": "selection"},
        delivery_resources=(resource,),
        project_file_policy={"copy_categories": ["images"]},
    )

    assert success is True
    assert sender.last_error_code == ""
    assert sender.last_request_path == tmp_path / "request.json"
    assert backend.calls == [
        {
            "workspace": tmp_path,
            "project_json_path": tmp_path / "project.json",
            "task_context": {"selection_id": "selection"},
            "delivery_resources": (resource,),
            "project_file_policy": {"copy_categories": ["images"]},
        }
    ]


def test_codegen_selection_wrapper_reports_unavailable_backend(
    monkeypatch,
):
    monkeypatch.setattr(
        module,
        "create_codegen_backend",
        lambda *, settings_manager: None,
    )

    sender = module.SaveAreaToScrephCode(object())

    assert (
        sender.send_selection_v2(
            canonical_project_path=Path("project.json"),
            workspace=Path("."),
            task_context={},
        )
        is False
    )
    assert sender.last_error_code == "adapter_unavailable"
