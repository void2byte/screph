"""Source/cleanup contracts, not a Windows visual qualification."""
from types import SimpleNamespace
import json

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from application_test_lab.journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from application_test_lab.journeys.sam_preloader import SAMPreloadExecution, _ControlledLoad
from application_test_lab.plans import RunPlan
from application_test_lab.registry import create_execution
from screen_selector.cv.methods.core.model_preloader import SAMPreloader


def test_sam_journey_is_allowlisted_and_rejects_unbounded_parameters(tmp_path):
    plan = RunPlan(("cv.sam-preloader",)).validated()
    assert plan.parameters["cv.sam-preloader"] == {"step_delay_ms": 80, "screenshots": True}
    execution = create_execution("cv.sam-preloader", SimpleNamespace(workspace_root=tmp_path),
                                 parameters=plan.parameters["cv.sam-preloader"])
    assert isinstance(execution, SAMPreloadExecution)
    assert not execution.prepare_scene
    with pytest.raises(ValueError, match="Unknown parameters"):
        RunPlan(("cv.sam-preloader",), {"cv.sam-preloader": {"load": "arbitrary callable"}}).validated()
    execution.deleteLater()


def test_sam_journey_requires_real_managed_windows_surface(qt_application, tmp_path):
    execution = SAMPreloadExecution(SimpleNamespace(workspace_root=tmp_path), parameters={})
    with pytest.raises(PrerequisiteUnavailable, match="managed Windows"):
        next(execution.journey(execution))
    assert execution.owner is None and execution.service is None
    execution.deleteLater()


@pytest.mark.parametrize("cancel", [False, True])
def test_journey_cleanup_waits_for_real_production_preloader_thread(qtbot, qt_application, tmp_path, monkeypatch, cancel):
    from vision.sam.lifecycle import file_identity
    checkpoint = tmp_path / "mobile_sam.pt"
    checkpoint.write_bytes(b"not a model")
    settings = SimpleNamespace(get_setting=lambda key, default=None, expected_type=None:
                               str(tmp_path) if key == "sam.models_dir" else default)
    execution = SAMPreloadExecution(SimpleNamespace(workspace_root=tmp_path), parameters={"screenshots": False})
    execution.output.mkdir(parents=True)
    execution.owner = QWidget()
    execution.owner.show()
    execution.load = _ControlledLoad()
    execution.service = SAMPreloader(qt_application, load=execution.load)
    service, owner = execution.service, execution.owner
    service.request(owner, "SAM-Mobile", settings_manager=settings)
    qtbot.waitUntil(execution.load.entered[0].is_set)
    thread = service._active
    observed = []

    def finished(ex, error="", details="", *, blocked=False):
        observed.append((service.is_busy, isValid(owner), thread.wait(0) if isValid(thread) else True))
        ex.cleanup.close()
        ex.done = True

    monkeypatch.setattr(LiveJourneyExecution, "_finish", finished)
    if cancel:
        execution.cancel()
    else:
        execution._finish("injected scenario failure")
    qtbot.waitUntil(lambda: execution.done, timeout=5000)
    assert observed == [(False, False, True)]
    evidence = json.loads((execution.output / "sam-preloader-evidence.json").read_text("utf-8"))
    assert evidence["workers_settled"] and evidence["owned_window_destroyed"]
    assert execution.load.calls == 1 and execution.load.active == 0
    execution.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
