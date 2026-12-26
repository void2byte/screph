from types import SimpleNamespace

import pytest

from screen_selector.selector.application import result_open_service as service


@pytest.mark.parametrize("failed", [False, True])
def test_open_ros_result_uses_owner_code_view_without_handoff(tmp_path, monkeypatch, failed):
    from ros_integration import code_target
    from screen_selector.selector.persistence import project_location
    current = tmp_path / "project.json"
    current.write_text("{}")
    location = SimpleNamespace(canonical_path=tmp_path / "source.json", workspace_root=tmp_path)
    window = SimpleNamespace(settings_manager=object(),
        canvas_controller=SimpleNamespace(current_project_file_path=str(current)))
    handler = SimpleNamespace(main_window_ref=window, get_save_profile=lambda: object(),
                              _current_program_mode=lambda: "general")
    monkeypatch.setattr(service, "resolve_open_result_kind", lambda *_a, **_k: "ros_workspace")
    monkeypatch.setattr(project_location, "resolve_project_location", lambda path: location)
    calls, warnings = [], []
    def open_code(*args, **kwargs):
        calls.append((args, kwargs))
        if failed:
            raise ValueError("unverified package")
    monkeypatch.setattr(code_target, "open_saved_ros_result_code", open_code)
    monkeypatch.setattr(service.notifications, "warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(service.external_tool_service, "open_current_project_folder",
                        lambda *_a: pytest.fail("folder fallback"))
    service.open_result(handler)
    assert calls == [((location.canonical_path, tmp_path),
                     dict(settings_manager=window.settings_manager, parent=window))]
    assert bool(warnings) is failed
