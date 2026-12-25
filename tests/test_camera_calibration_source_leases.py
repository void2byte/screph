"""Acquisition leases revoke camera authority without depending on each frame."""
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QCheckBox, QWidget

from ai_agent.chat.transient_images import AgentTransientImage
from camera_calibration.assistant import CameraCalibrationAgentPort
from camera_calibration.domain import AcquisitionGeometry
from camera_calibration.ui.assistant import CameraAssistantPanel
from screen_selector.selector.application.camera_calibration_workspace import CameraCalibrationWorkspace, source_context_key
from tests.test_camera_calibration_assistant import FakeTransport


def test_acquisition_key_tracks_full_geometry_and_revision_but_not_frame_pixels():
    source = {"source_id":"camera-a", "source_revision":"lease-a", "geometry":AcquisitionGeometry((640,480),"raw")}
    key = source_context_key(source)
    assert source_context_key({**source,"frame_sequence":120,"frame_pixels":object(),"camera_identity":"renamed"}) == key
    assert source_context_key({**source,"geometry":replace(source["geometry"], orientation=90)}) != key
    assert source_context_key({**source,"source_revision":"lease-b"}) != key


@pytest.mark.parametrize("mode,error,allowed", [
    ("general", "", True), ("industrial", "", True), ("uav", "", True),
    ("gui_automation", "", False), ("ground_robotics", "program_mode_deferred", False),
])
def test_workspace_admission_obeys_mode_coordinator(mode, error, allowed):
    workspace = SimpleNamespace(_mode=mode, ALLOWED_MODES=CameraCalibrationWorkspace.ALLOWED_MODES,
        owner=SimpleNamespace(program_mode_transition_service=SimpleNamespace(projection_error=error)))
    assert CameraCalibrationWorkspace.admitted(workspace) is allowed


def test_workspace_source_change_revokes_photo_research_and_confirmation(qtbot):
    release, started = Event(), Event()
    class Delayed(FakeTransport):
        def search(self,query,cancelled):
            started.set(); release.wait(3)
            return super().search(query,cancelled)
    class Workspace(CameraCalibrationWorkspace):
        def __init__(self):
            QObject.__init__(self)
            self.source = {"source_id":"camera-a","source_revision":"lease-a","geometry":AcquisitionGeometry((640,480),"raw")}
            self._consumer_target=None; self._source_lease=""; self._refreshing_source_lease=False
            self._mode="general"; self.owner=SimpleNamespace(program_mode_transition_service=None)
        def _current_source_context(self):
            return self.source
    workspace = Workspace()
    dialog = QWidget(); qtbot.addWidget(dialog)
    workspace.dialog=dialog
    workspace._refresh_source_lease(workspace.source)
    cancelled=[]
    dialog.cancel_work=lambda: cancelled.append("cancel")
    dialog.raw_confirmed=QCheckBox(dialog); dialog.raw_confirmed.setChecked(True)
    provider=lambda: None
    dialog._frame_provider=provider
    dialog.set_frame_provider=lambda value: setattr(dialog,"_frame_provider",value)
    workspace.source_panel=SimpleNamespace(current_source_type=lambda:"camera")
    workspace.capture=SimpleNamespace(controller=SimpleNamespace(source_controller=SimpleNamespace(calibration_frame_snapshot=provider)))
    port = CameraCalibrationAgentPort(lambda:{"session_id":"session","revision":1,"source_key":dialog._active_source_key,
        "dataset_source_key":"captured-camera-a","validation_profile_ref":{"id":"candidate"},"new_validation_count":3})
    panel=CameraAssistantPanel(port=port,parent=dialog,transport=Delayed())
    confirmations=[]
    dialog.extensions=SimpleNamespace(assistant=panel,library=SimpleNamespace(set_source_context=lambda source: confirmations.append(source)))
    photo=AgentTransientImage("equipment",1,1,b"\x00\x00\x00\xff",source={"kind":"camera_equipment"})
    panel.adapter.register_image(photo)
    lease=port.revision()
    job=panel.adapter.research.start("search","camera model")["job_id"]
    qtbot.waitUntil(started.is_set)
    workspace.source={**workspace.source,"frame_sequence":2}
    workspace._source_changed()
    assert port.revision()==lease and not cancelled and dialog.raw_confirmed.isChecked()
    workspace.source={**workspace.source,"source_revision":"lease-b"}
    workspace._source_changed()
    assert cancelled==["cancel"] and not dialog.raw_confirmed.isChecked() and confirmations
    with pytest.raises(ValueError,match="context_stale"):
        port.require_revision(lease)
    with pytest.raises(ValueError,match="image_stale"):
        panel.adapter.require_current_image(photo)
    assert not panel.adapter.research.is_busy
    assert port.capture_context()["dataset_source_key"]=="captured-camera-a"
    assert port.capture_context()["new_validation_count"]==3
    release.set()
    qtbot.wait(30)
    assert not panel.adapter.research._jobs[job]["output"]
    dialog.close()
