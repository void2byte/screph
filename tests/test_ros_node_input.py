"""Authored input identity and actual finite acquisition, without ROS in host."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from ros_integration.node_input import SCHEMA, configured_input, topic_input, interface_input, validate_input
from ros_integration.project_input import REF, freeze_project_input, read_project_input, write_project_input, _project_id
from ros_integration.settings_schema import RosConfig
from tests.test_ros_integration_frames_export import applied_cv_project


def test_default_is_logical_interface_and_not_capture_or_global_topic():
    assert configured_input(RosConfig(input_topic="/another")) == interface_input()


@pytest.mark.parametrize("value", [
    {**topic_input(), "topic": "node-name"},
    {**topic_input(), "unexpected": 1},
    {"schema": SCHEMA, "mode": "camera", "device": True, "backend": "auto", "width": 0, "height": 0},
    {"schema": SCHEMA, "mode": "camera", "device": "rtsp://user:secret@camera/live", "backend": "auto", "width": 0, "height": 0},
    {"schema": SCHEMA, "mode": "image_folder", "path": "images", "repeat": False, "interval_ms": 0, "order": "name"},
    {"schema": SCHEMA, "mode": "network_stream", "url": "rtsp://user:secret@camera/live", "url_env": "", "open_timeout_ms": 1000, "read_timeout_ms": 1000},
    {"schema": SCHEMA, "mode": "network_stream", "url": "https://camera/live?token=secret", "url_env": "", "open_timeout_ms": 1000, "read_timeout_ms": 1000},
])
def test_invalid_and_secret_contracts_fail_without_echoing_secret(value):
    with pytest.raises(ValueError) as error:
        validate_input(value)
    assert "secret" not in str(error.value)


def test_saved_input_survives_defaults_change_and_missing_reference_fails(applied_cv_project):
    project, _ = applied_cv_project
    original = topic_input("/education/live", "reliable")
    assert freeze_project_input(project, RosConfig(node_input=original, domain_id=187)) == original
    assert freeze_project_input(project, RosConfig(node_input=topic_input("/other"))) == original
    from ros_integration.project_input import frozen_project_config
    assert frozen_project_config(project, RosConfig(domain_id=0)).domain_id == 187
    write_project_input(project, interface_input(), expected_project_id=_project_id(project))
    assert read_project_input(project)["mode"] == "ros_interface"
    pointer = project.parent / ".screph/ros-output.json"
    pointer.write_text(json.dumps({"node_input_sha256": "referenced"}))
    (project.parent / REF).unlink()
    with pytest.raises(ValueError, match="missing"):
        freeze_project_input(project, RosConfig())


def test_project_identity_or_hash_change_is_not_silently_accepted(applied_cv_project):
    project, _ = applied_cv_project
    write_project_input(project, topic_input(), expected_project_id=_project_id(project))
    path = project.parent / REF
    value = json.loads(path.read_bytes()); value["project_id"] = "foreign"
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="identity"):
        read_project_input(project)


def test_node_widget_roundtrip_and_mode_visibility(qtbot):
    from ros_integration.ui.node_input import RosNodeInputWidget
    widget = RosNodeInputWidget(); qtbot.addWidget(widget); widget.show()
    assert widget.get_input() == interface_input()
    value = topic_input("/education/live", "reliable")
    widget.set_input(value)
    assert widget.get_input() == value
    assert widget.location.isVisible() and not widget.device.isVisible()
    widget.set_input({"schema": SCHEMA, "mode": "camera", "device": 3, "backend": "auto", "width": 1672, "height": 941})
    assert widget.get_input()["device"] == 3 and widget.device.isVisible()
    assert not widget.location.isVisible()
    widget.mode.setCurrentIndex(widget.mode.findData("network_stream")); widget.location.setText("http://localhost/live")
    widget.mode.setCurrentIndex(widget.mode.findData("ros_interface"))
    assert widget.get_input() == interface_input()
    widget.mode.setCurrentIndex(widget.mode.findData("network_stream"))
    assert widget.get_input()["url"] == "http://localhost/live"


def test_real_reader_preserves_all_folder_frames_and_ends_without_repeat(tmp_path):
    import cv2
    import numpy as np
    package = tmp_path / "reader_package"; package.mkdir(); (package / "__init__.py").write_text("")
    template = Path(__file__).parents[1] / "ros_integration/package_templates/source_reader.py.txt"
    shutil.copyfile(template, package / "source_reader.py")
    images = tmp_path / "images"; images.mkdir()
    for name, value in (("c.png", 30), ("a.png", 10), ("b.png", 20)):
        assert cv2.imwrite(str(images / name), np.full((32, 40, 3), value, np.uint8))
    script = tmp_path / "probe.py"
    script.write_text('''
import json, time
from reader_package.source_reader import SourceReader
if __name__ == '__main__':
    reader=SourceReader({'mode':'image_folder','path':'images','interval_ms':1,'repeat':False,'order':'name'})
    values=[]
    try:
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            event=reader.poll()
            if event:
                if event[0]=='frame':
                    values.append(int(event[1][0][0,0,0]))
                    time.sleep(.1)
                    reader.acknowledge()
                elif event[0]=='eof': break
                else: raise AssertionError(event)
            time.sleep(.01)
        assert values==[10,20,30],values
        assert reader.state=='eof'
    finally: reader.close()
    assert reader.cleanup_complete
    print(json.dumps(values))
''')
    result = subprocess.run([sys.executable, str(script)], cwd=tmp_path, text=True, capture_output=True, timeout=25)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [10, 20, 30]


def test_blocked_camera_reader_stop_is_bounded_and_child_is_reaped(tmp_path):
    package = tmp_path / "reader_package"; package.mkdir(); (package / "__init__.py").write_text("")
    shutil.copyfile(Path(__file__).parents[1] / "ros_integration/package_templates/source_reader.py.txt", package / "source_reader.py")
    (tmp_path / "blocked.py").write_text("import time\ndef capture(config, output, stop, consumed):\n    output.put(('ready',None))\n    time.sleep(60)\n")
    script = tmp_path / "probe.py"
    script.write_text('''
import time
from reader_package import source_reader
from blocked import capture
if __name__ == '__main__':
    source_reader._capture=capture
    reader=source_reader.SourceReader({'mode':'camera'})
    try:
        deadline=time.monotonic()+10
        while reader.poll() is None:
            assert time.monotonic()<deadline
            time.sleep(.02)
        start=time.monotonic()
        reader.request_stop()
        assert time.monotonic()-start<.1
        while not reader.cleanup_complete and time.monotonic()-start<5:
            reader.reap_stopped();time.sleep(.03)
        assert reader.cleanup_complete and reader.forced_close
    finally: reader.close()
''')
    result = subprocess.run([sys.executable, str(script)], cwd=tmp_path, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_camera_adapter_uses_selected_device_geometry_and_releases(tmp_path):
    package = tmp_path / "reader_package"; package.mkdir(); (package / "__init__.py").write_text("")
    shutil.copyfile(Path(__file__).parents[1] / "ros_integration/package_templates/source_reader.py.txt", package / "source_reader.py")
    script = tmp_path / "probe.py"
    script.write_text('''
import json, threading
import cv2, numpy as np
from reader_package.source_reader import _capture
stop=threading.Event();events=[];settings=[];released=[];opened=[]
class Camera:
    count=0
    def isOpened(self): return True
    def set(self,key,value): settings.append((key,value));return True
    def read(self):
        self.count+=1
        if self.count>3: stop.set();return False,None
        return True,np.full((24,32,3),self.count,np.uint8)
    def release(self): released.append(True)
def open_camera(device,backend): opened.append((device,backend));return Camera()
class Output:
    def put(self,value,timeout): events.append(value)
cv2.VideoCapture=open_camera
_capture({'mode':'camera','device':3,'backend':'dshow','width':32,'height':24},Output(),stop,threading.Event())
assert opened==[(3,cv2.CAP_DSHOW)]
assert settings==[(cv2.CAP_PROP_FRAME_WIDTH,32),(cv2.CAP_PROP_FRAME_HEIGHT,24)]
assert released==[True]
assert [int(event[1][0][0,0,0]) for event in events]==[1,2,3]
print('camera-contract-passed')
''')
    result = subprocess.run([sys.executable, str(script)], cwd=tmp_path, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0 and "camera-contract-passed" in result.stdout


def test_project_input_ui_restores_domain_before_explicit_edit(qtbot, applied_cv_project):
    from tests.test_ros_integration_ui import make_dialog, click_and_wait
    from ros_integration.project_input import read_project_binding
    project, _ = applied_cv_project
    write_project_input(project, topic_input("/saved/image"), expected_project_id=_project_id(project), domain_id=187,
                        image_topic="/saved/ports", result_topic="/saved/results", output_qos="sensor_data")
    dialog, _ = make_dialog(qtbot, RosConfig(project_path=str(project), domain_id=0))
    assert dialog.domain.value() == 187
    assert dialog.node_input.get_input()["topic"] == "/saved/image"
    assert dialog.image_topic.text() == "/saved/ports" and dialog.result_topic.text() == "/saved/results"
    assert dialog.output_qos.currentData() == "sensor_data"
    dialog.node_input.location.setText("/changed/image")
    click_and_wait(qtbot, dialog, dialog.node_input_apply)
    binding = read_project_binding(project)
    assert binding["domain_id"] == 187 and binding["input"]["topic"] == "/changed/image"
    assert binding["program"] == {"image_topic": "/saved/ports", "result_topic": "/saved/results", "output_qos": "sensor_data"}
    assert "Сохраните проект заново" in dialog._status_source
