"""Practice uses the public host path. Tests have no dependency on a desktop or live device."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import json
import subprocess
import sys
from zipfile import ZipFile

import pytest

from runtime.host_capture.protocol import CaptureError
from runtime.host_execution import practice, recipe
from runtime.host_execution.console import _assignment
from runtime.host_execution.owner import ExecutionNode
from runtime.host_execution.practice_device import PracticeDevice
from runtime.host_execution.practice_route import PracticeTarget, read_profile
from runtime.host_execution.protocol import Refused
from runtime.host_execution.testing import RecordingDrag, connect
from runtime.program.history import HistoryView
from runtime.sources import CoordinateSpace, SourceFrame
from tests.test_runtime_host_capture import Tape, endpoint


class Surface(Tape):
    def __init__(self, *, focused):
        super().__init__()
        self.spec = replace(self.spec, kind="window",
                            coordinate_space=CoordinateSpace("pixels", "v2", *recipe.SIZE))
        self.focused, self.done = focused, False

    def read_next(self, timeout=None):
        ref = super().read_next().frame_ref
        w, h = recipe.SIZE
        pixels = bytearray(bytes(reversed(recipe.EMPTY)) * w * h)
        for (x, y), color in (
                (recipe.FOCUS, recipe.ACTIVE if self.focused else recipe.INACTIVE),
                (recipe.START, recipe.EMPTY if self.done else recipe.ORIGIN),
                (recipe.END, recipe.DONE if self.done else recipe.TARGET)):
            for dy in range(-12, 13):
                pos = (w * (y + dy) + x - 12) * 3
                pixels[pos:pos + 75] = bytes(reversed(color)) * 25
        return SourceFrame(ref, w, h, w * 3, "bgr8", bytes(pixels))


class Fixture(RecordingDrag):
    def __init__(self, tape, focus_works):
        super().__init__()
        self.tape = tape
        self.focus_works = focus_works
        self.operations = (recipe.DRAG,) if tape.focused else (recipe.ACTIVATE, recipe.DRAG)

    def validate(self, operation, arguments, binding):
        recipe.placement(operation, arguments, binding)

    def perform(self, operation, arguments, binding, checkpoint):
        checkpoint("moving")
        checkpoint("applying")
        self.calls.append(operation)
        if operation == recipe.ACTIVATE:
            self.tape.focused = self.focus_works
        else:
            assert self.tape.focused
            self.tape.done = True
        return "confirmed"


@pytest.mark.parametrize(("focused", "works", "calls", "status"), [
    (True, True, [recipe.DRAG], "confirmed"),
    (False, True, [recipe.ACTIVATE, recipe.DRAG], "confirmed"),
    (False, False, [recipe.ACTIVATE], "unconfirmed"),
])
def test_practice_rechecks_focus_before_drag_and_never_resubmits(tmp_path, monkeypatch, focused, works, calls, status):
    surface = Surface(focused=focused)
    device = Fixture(surface, works)

    def open_link(_, run_id, *, permission):
        assert permission == recipe.ACTIVATE_TRANSFER
        node = ExecutionNode(tmp_path, resource=device.resource, run=run_id, release=recipe.RELEASE,
                             open_pair=lambda _: (endpoint(surface, slot=recipe.SLOT), device),
                             clock_ns=lambda: surface.frames * 100 + 5)
        return connect(node, lose_receipt=True)

    monkeypatch.setattr(practice, "open_practice", open_link)
    path = tmp_path / "report"
    code = practice.practice(None, path, permission=recipe.ACTIVATE_TRANSFER)
    saved = json.loads((path / "status.json").read_bytes())
    assert code == (0 if works else 2) and saved["status"] == status
    assert device.calls == calls and saved["cleanup_complete"] and saved["revoked"]
    assert saved["events"][0]["status"] == "unknown"
    events = HistoryView.open(path / "history.sqlite3").events()["events"]
    assert [r["data"]["operation"] for r in events if r["phase"] == "intent"] == calls
    assert ("notice" in saved) == (not works)
    with pytest.raises(FileExistsError):
        practice.practice(None, path, permission=recipe.ACTIVATE_TRANSFER)


def test_practice_assignment_cannot_choose_an_existing_window_or_a_command(tmp_path):
    a = dict(run="run", node="vm1", release=recipe.RELEASE, driver="warp", permission="one-drag",
             commands=dict(pid=11, ticket="1" * 32), control=dict(pid=12, ticket="2" * 32))
    assert _assignment(a) == a
    for changes in (dict(hwnd=11), dict(pid=77), dict(backend="hid"), dict(release="other"),
                    dict(permission=True), dict(control=a["commands"]), dict(commands={"ticket": "1"})):
        with pytest.raises(Refused):
            _assignment(dict(a, **changes))
    profile = tmp_path / "trusted"
    profile.touch()
    target = PracticeTarget("vm1", profile, "D:/Screph", "D:/Python/python.exe", "warp",
                            dict(host="192.0.2.2", ports=dict(frames=57001, commands=57002, control=57003)))
    assert "StrictHostKeyChecking=yes" in target.lane("control")
    with pytest.raises(Refused):
        target.lane("commands & extra")
    with pytest.raises(CaptureError):
        replace(target, root="D:/test && other").lane("commands")
    profile.write_text(json.dumps({"hwnd": 123}))
    with pytest.raises(Refused):
        read_profile(profile)


def test_stop_only_reports_no_operations_and_declines_effects_before_loading_input(tmp_path):
    device = PracticeDevice(None, permission=recipe.STOP_ONLY)
    tape = Surface(focused=False)
    owner = ExecutionNode(tmp_path, resource=recipe.RESOURCE, run="run", release=recipe.RELEASE,
                          open_pair=lambda _: (endpoint(tape, slot=recipe.SLOT), device),
                          clock_ns=lambda: tape.frames * 100 + 5)
    with connect(owner) as link:
        assert link.spec.details["observation_only"] and not link.executor.grant.operations
        assert practice.recognize(link.read_next(2)).values["ready"]
        with pytest.raises(Refused, match="observation_only"):
            link.executor.describe()
        with pytest.raises(Refused, match="no_permission"):
            device.validate(recipe.DRAG, recipe.arguments(), link.binding)
        link.request_stop("test")
    assert link.cleanup_complete and link.executor.revoked


def test_practice_rejects_modified_rectangles_and_activation_payloads():
    binding = endpoint(Surface(focused=False), slot=recipe.SLOT).binding
    assert recipe.placement(recipe.ACTIVATE, {}, binding) == ((-800, 240, 1, 1),)
    for op, args in [(recipe.ACTIVATE, {"x": 1}), (recipe.DRAG, dict(recipe.arguments(), end=[1, 1, 2, 2]))]:
        with pytest.raises(Refused):
            recipe.placement(op, args, binding)


def test_standalone_practice_kit_has_no_application_or_driver_setup(tmp_path):
    from scripts.dev.build_executor_node import build

    archive = tmp_path / "kit.zip"
    assert build(archive) == build(tmp_path / "copy.zip")
    with ZipFile(archive) as kit:
        manifest = json.loads(kit.read("practice-node.json"))
        assert manifest["schema"] == "screph.practice.windows.8"
        assert "defusedxml>=0.7.1" in manifest["requires"]
        assert set(kit.namelist()) == set(manifest["files"]) | {"practice-node.json"}
        for path, digest in manifest["files"].items():
            assert path.endswith(".py") or path == "screph_input/MouseMoveData.xml"
            assert not any(term in path for term in ("native_driver/", "practice_route", "ssh.py"))
            assert sha256(kit.read(path)).hexdigest() == digest
        kit.extractall(tmp_path / "node")
    check = """
from pathlib import Path
import sys
root = Path.cwd()
sys.path.insert(0, str(root))
from runtime.host_capture import window
from runtime.host_execution import console, practice_device, practice_window
from screph_input.input_devices import actions, faker_input
for name, mod in sys.modules.items():
    if name.split('.')[0] in ('screph_input', 'screph_capture', 'screph_process', 'runtime', 'screph_client'):
        assert Path(mod.__file__).resolve().is_relative_to(root)
"""
    subprocess.run([sys.executable, "-B", "-I", "-c", check], cwd=tmp_path / "node", timeout=40, check=True)
