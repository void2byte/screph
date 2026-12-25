"""Existing interpreters are checked individually and an explicit choice persists."""

from pathlib import Path
import sys

import pytest

from runtime.dependencies.manifest import (
    SOURCE_GLOBAL, SOURCE_CUSTOM, default_runtime_dependency_manifest,
)
from runtime.dependencies.probes import ProbeResult
from runtime.dependencies.service import RuntimeDependencyService, RuntimeDependencyServiceError
from runtime.dependencies.state_store import RuntimeDependencyStateStore
from settings_modules.settings_manager import SettingsManager


def _service(tmp_path, *, candidates=(), settings=None):
    return RuntimeDependencyService(
        settings_manager=settings or SettingsManager(str(tmp_path / "settings.json")),
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=candidates,
    )


def test_later_candidate_satisfies_whole_component_including_workers(tmp_path, monkeypatch):
    first, second = str(tmp_path / "first-python"), str(tmp_path / "second-python")
    service = _service(tmp_path, candidates=((first,), (second,)))
    ml = default_runtime_dependency_manifest().component("ml.runtime")
    for package in ml.packages:
        service.set_component_package_enabled("ml.runtime", package.id, package.id == "torch")
    service.set_component_source("ml.runtime", SOURCE_GLOBAL)
    seen = []

    def probe(command, *, required_imports=()):
        seen.append((tuple(command), tuple(required_imports)))
        missing = "training_experiments.inference_worker" if command[0] == first else ""
        return ProbeResult(
            "broken" if missing else "valid", command[0], "3.12.10",
            f"Missing imports: {missing}" if missing else "",
        )

    monkeypatch.setattr("runtime.dependencies.service.probe_python_environment", probe)
    results = service.python_candidates_for_component("ml.runtime")
    assert [(item.path, item.status) for item in results] == [(first, "broken"), (second, "valid")]
    assert "inference_worker" in results[0].error
    snapshot = service.refresh_status(save=False, component_ids=("ml.runtime",))
    state = next(item for item in snapshot.components if item.id == "ml.runtime")
    assert state.detected_global_path == second and state.status == "valid"
    assert service.python_command_for_component("ml.runtime") == [second]
    assert all(set(imports) == {*ml.required_imports, "torch"} for _, imports in seen)


def test_manual_choice_persists_and_disappearance_never_uses_other_python(tmp_path, monkeypatch):
    chosen = tmp_path / "my environment" / "python.exe"
    chosen.parent.mkdir()
    chosen.write_text("owned interpreter fixture", encoding="utf-8")
    service = _service(tmp_path, candidates=((sys.executable,),))

    def probe(command, *, required_imports=()):
        return ProbeResult(
            "valid" if Path(command[0]).is_file() else "missing", command[0], "3.12.10",
        )

    monkeypatch.setattr("runtime.dependencies.service.probe_python_environment", probe)
    results = service.python_candidates_for_component("cv.runtime", additional_paths=(str(chosen),))
    assert results[0].path == str(chosen) and results[0].is_valid
    service.set_component_custom_path("cv.runtime", results[0].path)
    assert service.settings_manager.save_settings()

    restarted = _service(tmp_path, candidates=((sys.executable,),))
    assert restarted.load_policy()["cv.runtime"]["selected_source"] == SOURCE_CUSTOM
    assert restarted.python_command_for_component("cv.runtime") == [str(chosen)]
    chosen.unlink()
    snapshot = restarted.refresh_status(component_ids=("cv.runtime",))
    state = next(item for item in snapshot.components if item.id == "cv.runtime")
    assert state.status == "missing" and state.global_status == "valid"
    assert state.selected_source == SOURCE_CUSTOM and state.custom_path == str(chosen)
    with pytest.raises(RuntimeDependencyServiceError, match="missing"):
        restarted.python_command_for_component("cv.runtime")
    assert restarted.python_candidates_for_component("cv.runtime")[0].status == "missing"


def test_incompatible_custom_choice_reports_problem_without_substitution(tmp_path, monkeypatch):
    chosen = tmp_path / "python.exe"
    chosen.write_text("owned interpreter fixture", encoding="utf-8")
    service = _service(tmp_path, candidates=((sys.executable,),))
    service.set_component_custom_path("cv.runtime", str(chosen))

    def probe(command, *, required_imports=()):
        if command[0] == str(chosen):
            return ProbeResult("broken", str(chosen), "3.12.10", "Missing imports: cv2")
        return ProbeResult("valid", command[0], "3.12.10")

    monkeypatch.setattr("runtime.dependencies.service.probe_python_environment", probe)
    state = next(item for item in service.refresh_status(
        component_ids=("cv.runtime",),
    ).components if item.id == "cv.runtime")
    assert state.status == "broken" and "cv2" in state.last_error
    assert state.path == str(chosen) and state.custom_path == str(chosen)
    assert service.load_policy()["cv.runtime"]["selected_source"] == SOURCE_CUSTOM


def test_candidate_cancellation_does_not_probe_next_or_change_settings(tmp_path, monkeypatch):
    service = _service(tmp_path, candidates=(("first",), ("second",)))
    initial = service.load_policy()
    called = []

    def probe(command, *, required_imports=()):
        called.append(command[0])
        return ProbeResult("valid", command[0], "3.12.10")

    def checkpoint():
        if called:
            raise InterruptedError("cancelled")

    monkeypatch.setattr("runtime.dependencies.service.probe_python_environment", probe)
    with pytest.raises(InterruptedError, match="cancelled"):
        service.python_candidates_for_component("cv.runtime", cancel_check=checkpoint)
    assert called == ["first"] and service.load_policy() == initial
