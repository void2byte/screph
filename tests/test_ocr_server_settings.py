"""Recognition server tab and the server process entry; no model, no network."""
import json
import os
import sys
from types import SimpleNamespace

import pytest

from gui import ocr_server_settings, recognition_server_process
from gui.cv_settings_view_model import CVSettingsViewModel
from gui.ocr_server_settings import OCRServerSettings
from gui.recognition_server_process import RecognitionServerProcess
from settings_core.stores import get_nested, set_nested
from vision.ocr_neural import NeuralOCRExecution
from vision.recognition_options import REUSE_DEFAULTS


class _Store:
    def __init__(self, value=None):
        self.value = value

    def get_secret(self, name):
        assert name == "shared_key"
        return self.value

    def set_secret(self, name, value):
        assert name == "shared_key"
        self.value = value
        return True


DEFAULTS = dict(remote_enabled=False, remote_host="", remote_port=47631, remote_fallback="local",
                server_bind_address="", server_port=47631, server_allowed_clients="",
                server_projects="", server_autostart=False,
                **{f"server_{name}": default for name, default in REUSE_DEFAULTS.items()})


def _widget(qtbot, store=None, **values):
    store = store or _Store()
    # Each test owns its server process; the program shares one between its tab and autostart.
    widget = OCRServerSettings(store_factory=lambda: store, server=RecognitionServerProcess())
    widget._server.setParent(widget)
    qtbot.addWidget(widget)
    widget.set_values(**{**DEFAULTS, **values})
    return widget, store


def test_loading_is_not_an_edit_and_values_round_trip(qtbot):
    widget, _ = _widget(qtbot)
    changes = []
    widget.changed.connect(lambda: changes.append(widget.values()))
    stored = dict(DEFAULTS, remote_enabled=True, remote_host="192.168.1.10", remote_port=47700, remote_fallback="error",
                  server_bind_address="192.168.1.10", server_port=47701,
                  server_allowed_clients="192.168.1.20, 192.168.1.50",
                  server_projects="my-bot=C:\\markup\\project.json", server_autostart=True,
                  server_reuse_position=False, server_send_tracked_crop=False, server_reuse_ttl_s=125)
    widget.set_values(**stored)
    assert changes == [] and widget.values() == stored
    assert not widget.reuse_controls["tracked_crop_percent"].isEnabled()
    widget.retranslate_ui()
    assert changes == [] and widget.values() == stored
    widget.remote_enabled_chk.setChecked(False)  # One user action, one commit.
    assert len(changes) == 1 and changes[0]["remote_enabled"] is False
    widget.server_autostart_chk.setChecked(False)
    assert len(changes) == 2 and changes[1]["server_autostart"] is False
    # A project entry that cannot be stored keeps its last stored value.
    widget.server_projects_edit.setText("relative.json")
    widget.server_projects_edit.editingFinished.emit()
    assert len(changes) == 2 and widget.invalid_fields() == ["server_projects"]
    assert widget.values()["server_projects"] == stored["server_projects"]


def test_reuse_settings_on_cv_page(qtbot, monkeypatch, tmp_path):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QScrollArea
    from gui.agent_settings_bindings.vision import bind_cv
    from gui.cv_settings_tab import CVSettingsTab
    from screen_selector.cv.methods.text_ocr.settings_access import ocr_server_settings as read_server
    from settings_modules.settings_manager import SettingsManager

    class Translation(QObject):
        language_changed = Signal(str)

    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_args: translation)
    path = str(tmp_path / "settings.json")
    owner = RecognitionServerProcess()
    monkeypatch.setattr(ocr_server_settings, "OCRServerSettings",
                        lambda parent: OCRServerSettings(parent, store_factory=_Store, server=owner))
    monkeypatch.setattr(CVSettingsTab, "_load_runtime_dependency_status", lambda *a, **k: None)
    page = CVSettingsTab(SettingsManager(path))
    qtbot.addWidget(page)
    page.resize(720, 480)
    page._ocr_section.set_expanded(True)
    page.ocr_tabs.setCurrentIndex(page.ocr_tabs.count() - 1)
    page.show()
    QApplication.processEvents()
    widget = page.ocr_server
    controls = widget.reuse_controls
    scroll = page.settings_tab.findChild(QScrollArea)
    for editor in (widget.server_toggle_button, widget.server_panel_button, *controls.values(),
                   widget.key_generate_button, widget.key_copy_button, widget.key_paste_button):
        scroll.ensureWidgetVisible(editor)
        QApplication.processEvents()
        assert editor.isVisible() and editor.visibleRegion().boundingRect() == editor.rect(), editor.objectName()

    changes = []
    widget.changed.connect(lambda: changes.append(widget.values()))
    binding = bind_cv(page)
    binding.sync({"cv.ocr.server.send_tracked_crop": False})
    assert not controls["tracked_crop_percent"].isEnabled()
    binding.sync({"cv.ocr.server.send_tracked_crop": True})
    assert controls["tracked_crop_percent"].isEnabled() and not changes
    expected = dict(reuse_position=False, reuse_misses=False, reuse_text=False,
                    tracked_crop_percent=48, reuse_ttl_s=103, reuse_entries=3456,
                    reuse_mib=42, send_tracked_crop=False)
    for name, value in expected.items():
        if type(value) is bool:
            controls[name].click()
        else:
            controls[name].setValue(value)
            controls[name].editingFinished.emit()
    assert len(changes) == len(expected)
    assert not controls["tracked_crop_percent"].isEnabled()
    reopened = SettingsManager(path)
    runtime = read_server(reopened)
    assert {name: getattr(runtime, name) for name in expected} == expected
    loaded = CVSettingsViewModel.load(reopened)
    assert loaded.ocr_server_values() == widget.values()
    assert not owner.running()


def test_unfinished_address_is_never_stored(qtbot):
    widget, _ = _widget(qtbot, remote_host="192.168.1.10", server_allowed_clients="192.168.1.20")
    changes = []
    widget.changed.connect(lambda: changes.append(1))
    widget.remote_host_edit.setText("192.168.1")
    widget.remote_host_edit.editingFinished.emit()
    widget.server_clients_edit.setText("192.168.1.20; 192.168.1.50")
    widget.server_clients_edit.editingFinished.emit()
    assert changes == [] and set(widget.invalid_fields()) == {"remote_host", "server_allowed_clients"}
    # A commit caused by another control keeps the last stored values of these fields.
    assert widget.values()["remote_host"] == "192.168.1.10"
    assert widget.values()["server_allowed_clients"] == "192.168.1.20"
    widget.remote_host_edit.setText("192.168.1.41")
    widget.server_clients_edit.setText("192.168.1.20,192.168.1.50")
    widget.server_clients_edit.editingFinished.emit()
    assert changes == [1] and widget.values()["remote_host"] == "192.168.1.41"


def test_shared_key_stays_in_the_secret_store(qtbot):
    if ocr_server_settings.QGuiApplication.platformName() != "offscreen":
        pytest.skip("replaces the system clipboard")
    widget, store = _widget(qtbot)
    assert not widget.key_copy_button.isEnabled()
    widget.key_generate_button.click()
    assert store.value and len(store.value) >= 32 and widget.key_copy_button.isEnabled()
    shown = " ".join(label.text() for label in widget.findChildren(type(widget.key_status_label)))
    assert store.value not in shown  # The key is never displayed.
    assert "shared" not in json.dumps(widget.values())  # Nor does it enter the stored preferences.
    first = store.value
    ocr_server_settings.QGuiApplication.clipboard().setText("short")
    widget.key_paste_button.click()
    assert store.value == first  # A text that cannot be a key does not replace it.
    ocr_server_settings.QGuiApplication.clipboard().setText("p" * 40)
    widget.key_paste_button.click()
    assert store.value == "p" * 40


def test_server_start_needs_addresses_and_a_key(qtbot):
    widget, store = _widget(qtbot)
    widget.toggle_server()
    assert widget._server_state[0] == "invalid" and not widget.server_running()
    widget.set_values(**{**DEFAULTS, "server_bind_address": "192.168.1.10",
                         "server_allowed_clients": "192.168.1.20"})
    widget.toggle_server()
    assert widget._server_state[0] == "no_key" and not widget.server_running()
    assert "192.168.1.20" in widget.firewall_label.text() and "47631" in widget.firewall_label.text()


@pytest.mark.parametrize(("module", "entry", "arguments"), [
    (recognition_server_process.SERVER_MODULE, "--internal-recognition-lan-server", ["--parent-pid", "42"]),
    (ocr_server_settings.CLIENT_MODULE, "--internal-ocr-lan-client-probe", ["192.168.1.10", "47631"]),
])
def test_packaged_recognition_helpers_reenter_native_binary(monkeypatch, module, entry, arguments):
    monkeypatch.setattr(recognition_server_process, "is_packaged_runtime", lambda **_: True)
    process = recognition_server_process.helper_process(None, module, entry, arguments)
    assert process.program() == sys.executable
    assert process.arguments() == [entry, *arguments]
    assert not process.workingDirectory()


def _stub_source(tmp_path, body):
    package = tmp_path / "stub_lan"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "server.py").write_text(body, encoding="utf-8")
    return "stub_lan.server"


def test_server_process_states_follow_its_events(qtbot, tmp_path, monkeypatch):
    module = _stub_source(tmp_path, "\n".join((
        "import json, sys, time",
        "assert sys.argv[1] == '--parent-pid' and int(sys.argv[2]) > 0",
        "def emit(**row): print(json.dumps(row), flush=True)",
        "emit(event='starting')",
        "emit(event='ready', bind='192.168.1.10', port=47631, clients=['192.168.1.20'], threads=6, device='cuda',"
        " projects=['my-bot'])",
        "emit(event='request', served=3, server_ms=40)",
        "time.sleep(60)", "")))
    monkeypatch.setattr(recognition_server_process, "SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(recognition_server_process, "SERVER_MODULE", module)
    widget, _ = _widget(qtbot, _Store("k" * 48), server_bind_address="192.168.1.10",
                        server_allowed_clients="192.168.1.20")
    widget.toggle_server()
    assert widget.server_running() and widget._server_state[0] == "starting"
    qtbot.waitUntil(lambda: widget._server_state[1].get("served") == 3, timeout=20000)
    assert widget._server_state[0] == "ready" and "cuda" in widget.server_status_label.text()
    assert "my-bot" in widget.server_status_label.text()
    widget.toggle_server()  # The same button stops it.
    assert not widget.server_running() and widget._server_state[0] == "stopped"


def test_server_started_by_the_program_is_shown_and_stopped_by_the_tab(qtbot, tmp_path, monkeypatch):
    module = _stub_source(tmp_path, "\n".join((
        "import json, time",
        "print(json.dumps(dict(event='ready', bind='192.168.1.10', port=47631, threads=6, device='cpu',"
        " projects=[])), flush=True)",
        "time.sleep(60)", "")))
    monkeypatch.setattr(recognition_server_process, "SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(recognition_server_process, "SERVER_MODULE", module)
    owner = RecognitionServerProcess()
    monkeypatch.setattr(recognition_server_process, "_shared", owner)
    monkeypatch.setattr("vision.ocr_lan_contracts.read_shared_key", lambda: b"k" * 48)
    configured = SimpleNamespace(bind_address="192.168.1.10", port=47631, allowed_clients="192.168.1.20",
                                 projects="", autostart=False)
    monkeypatch.setattr("screen_selector.cv.methods.text_ocr.settings_access.ocr_server_settings",
                        lambda manager: configured)
    try:
        assert recognition_server_process.autostart_recognition_server(None) is False and not owner.running()
        configured.autostart = True
        configured.allowed_clients = ""  # An unusable configuration is not started.
        assert recognition_server_process.autostart_recognition_server(None) is False and not owner.running()
        configured.allowed_clients = "192.168.1.20"
        assert recognition_server_process.autostart_recognition_server(None) is True and owner.running()
        # A tab opened later binds to the same process.
        widget = OCRServerSettings(store_factory=lambda: _Store("k" * 48))
        qtbot.addWidget(widget)
        widget.set_values(**{**DEFAULTS, "server_bind_address": "192.168.1.10",
                             "server_allowed_clients": "192.168.1.20"})
        qtbot.waitUntil(lambda: widget._server_state[0] == "ready", timeout=20000)
        assert widget.server_running()
        widget.toggle_server()
        assert not owner.running() and widget._server_state[0] == "stopped"
    finally:
        owner.stop()
        owner.deleteLater()


def test_failed_server_start_reports_its_reason(qtbot, tmp_path, monkeypatch):
    module = _stub_source(tmp_path, "\n".join((
        "import json",
        "print(json.dumps(dict(event='error', error='OSError: address is not available')), flush=True)",
        "raise SystemExit(1)", "")))
    monkeypatch.setattr(recognition_server_process, "SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(recognition_server_process, "SERVER_MODULE", module)
    widget, _ = _widget(qtbot, _Store("k" * 48), server_bind_address="192.168.1.10",
                        server_allowed_clients="192.168.1.20")
    widget.toggle_server()
    qtbot.waitUntil(lambda: not widget.server_running(), timeout=20000)
    assert widget._server_state == ("failed", {"error": "OSError: address is not available"})
    assert "address is not available" in widget.server_status_label.text()


@pytest.mark.parametrize("reply,state", [
    ({"ok": True, "threads": 6, "device": "cuda", "round_trip_ms": 4.2}, "ok"),
    ({"ok": False, "error": "RecognitionError: refused"}, "failed"),
])
def test_connection_check_runs_outside_the_ui_thread(qtbot, tmp_path, monkeypatch, reply, state):
    module = _stub_source(tmp_path, "\n".join((
        "import json, sys",
        "assert sys.argv[1:] == ['192.168.1.10', '47631']",
        f"print(json.dumps({reply!r}))",
        f"raise SystemExit({0 if reply['ok'] else 1})", "")))
    monkeypatch.setattr(recognition_server_process, "SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(ocr_server_settings, "CLIENT_MODULE", module)
    widget, _ = _widget(qtbot, remote_host="192.168.1.10")
    widget.check_remote()
    assert not widget.remote_check_button.isEnabled()
    qtbot.waitUntil(lambda: widget._check_state[0] != "running", timeout=20000)
    assert widget._check_state[0] == state and widget.remote_check_button.isEnabled()
    assert widget.remote_status_label.text()
    widget.remote_host_edit.setText("not an address")
    widget.check_remote()
    assert widget._check_state[0] == "invalid"


def test_view_model_round_trips_recognition_server_preferences():
    class Settings:
        def __init__(self, values=None):
            self.values = dict(values or {})

        def get_setting(self, key, default=None, expected_type=None):
            value = get_nested(self.values, key, default)
            return expected_type(value) if expected_type is not None and value is not None else value

        def set_setting(self, key, value):
            set_nested(self.values, key, value)

    source = Settings({"cv": {"ocr": {
        "remote": {"enabled": 1, "host": "192.168.1.10", "port": "47700", "fallback": "error"},
        "server": {"bind_address": "192.168.1.41", "port": 47701, "allowed_clients": "192.168.1.20",
                   "projects": "my-bot=C:/markup/project.json", "autostart": 1}}}})
    view_model = CVSettingsViewModel.load(source)
    assert (view_model.ocr_remote_enabled, view_model.ocr_remote_host, view_model.ocr_remote_port,
            view_model.ocr_remote_fallback) == (True, "192.168.1.10", 47700, "error")
    target = Settings()
    view_model.persist(target)
    assert get_nested(target.values, "cv.ocr.remote") == {
        "enabled": True, "host": "192.168.1.10", "port": 47700, "fallback": "error"}
    assert get_nested(target.values, "cv.ocr.server") == {
        "bind_address": "192.168.1.41", "port": 47701, "allowed_clients": "192.168.1.20",
        "projects": "my-bot=C:/markup/project.json", "autostart": True, **REUSE_DEFAULTS}
    assert CVSettingsViewModel().ocr_remote_enabled is False


@pytest.mark.parametrize("diagnostics", [False, True])
@pytest.mark.parametrize("vm,limit", [(False, None), (True, None), (False, 8), (False, 12), (False, 16)])
def test_server_entry_composes_this_computers_settings(monkeypatch, capsys, tmp_path, vm, limit, diagnostics):
    from automation_runtime import recognition_hardware, recognition_lan_server as lan_server, recognition_service
    from screen_selector.cv.methods.text_ocr import settings_access
    from settings_modules.settings_manager import SettingsManager
    from vision import ocr_lan_contracts, ocr_lan_server, template_compute

    seen = {}
    project = tmp_path / "project.json"
    # This computer has no OpenCL driver. Do not benchmark the test runner.
    from vision import compute_inventory
    monkeypatch.setattr(compute_inventory, "inventory", lambda: {"fingerprint": "cpu", "opencl_devices": []})
    monkeypatch.setattr(recognition_hardware, "profile_path", lambda: tmp_path / "compute_profile.json")
    # The server raises itself and its text model worker above the other programs of the computer.
    monkeypatch.setattr(lan_server.process_priority, "set_process_priority",
                        lambda name, pid=None: seen.setdefault("priority", []).append((name, pid)) or True)
    monkeypatch.setattr(lan_server.process_priority, "process_priority", lambda pid=None: "above_normal")

    class Recognition:
        def __init__(self, projects, snapshot_root, *, text_recognizer, text_backends, lifecycle, on_wait,
                     cv_max_lanes, reuse):
            assert reuse["reuse_text"] is False
            assert reuse["reuse_entries"] == 41
            seen["limit"] = cv_max_lanes
            assert callable(on_wait) == diagnostics
            seen["lifecycle"] = lifecycle
            seen["recognition"] = (dict(projects), text_backends)
            seen["recognizer"] = text_recognizer

        def routes(self):
            return {"/evaluate": None}

        def status(self):
            return {}

        def close(self):
            seen["recognition_closed"] = True

    class Engine:
        backends = ("rapidocr_ppocrv6_small",)
        device = None

        def __init__(self, command, execution, on_worker=None):
            seen["engine"] = (command, execution)
            self.execution = execution
            on_worker(4242)  # the text model worker of this run

        def prepare(self, backend):
            seen["prepared"] = backend
            self.device = "cuda"

        def recognize(self, image, backend, timeout):
            return ({"lines": [], "seen": (backend, timeout)}, 0.0, 1.0)

        def close(self):
            seen["closed"] = True

    class Server:
        def __init__(self, bind, port, clients, key, engine, *, on_request, on_refused, routes, status_extra,
                     runtime_open=None):
            if bind == "172.20.70.1":
                raise OSError("address not available")
            self.server_address = (bind, port)
            seen.setdefault("listeners", []).append((bind, routes, engine))
            if bind != "192.168.1.10":
                return
            seen["server"] = (bind, port, clients, key)
            seen["routes"] = sorted(routes)
            seen["status"] = status_extra()
            self.clients = frozenset({"192.168.1.20"})
            assert callable(on_request) == diagnostics
            if on_request:
                on_request(dict(served=1, server_ms=41.6, client="192.168.1.20", path="/recognize",
                                shape=[25, 149]))
            on_refused(dict(client="192.168.1.20", path="/recognize", status=403,
                            error="authentication or clock check failed"))

        def serve_forever(self):
            seen.setdefault("served", []).append(self.server_address[0])

        def shutdown(self):
            seen.setdefault("shut_down", []).append(self.server_address[0])

        def server_close(self):
            seen.setdefault("server_closed", []).append(self.server_address[0])

    monkeypatch.setattr(sys, "argv", ["lan_server"])
    monkeypatch.setattr(SettingsManager, "instance", classmethod(lambda cls: object()))
    clients = "192.168.1.20,172.16.0.0/12" if vm else "192.168.1.20"
    monkeypatch.setattr(settings_access, "ocr_server_settings", lambda manager: settings_access.OCRServerSettings(
        bind_address="192.168.1.10", port=47631, allowed_clients=clients,
        projects=f"my-bot={project}", autostart=False, reuse_text=False, reuse_entries=41))
    # A virtual switch's host address inside an allowed client network gets its own listener.
    monkeypatch.setattr(ocr_lan_server, "local_ipv4_addresses",
                        lambda: ["192.168.1.10", "172.20.64.1", "172.20.70.1", "192.168.200.1"])
    monkeypatch.setattr(recognition_service, "ProjectRecognition", Recognition)
    monkeypatch.setattr(settings_access, "neural_ocr_command_for_panel", lambda panel: ["ocr-python"])
    monkeypatch.setattr(settings_access, "neural_ocr_execution_for_panel", lambda panel: NeuralOCRExecution(6, "auto"))
    monkeypatch.setattr(ocr_lan_contracts, "read_shared_key", lambda: b"k" * 48)
    monkeypatch.setattr(ocr_lan_server, "LocalEngine", Engine)
    monkeypatch.setattr(ocr_lan_server, "LanOCRServer", Server)
    args = [] if limit is None else ["--cv-max-lanes", str(limit)]
    lan_server.main(args + (["--diagnostics"] if diagnostics else []))
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    unavailable = ["listener_unavailable"] if vm else []
    if diagnostics:
        request_event = events.pop(1)
        assert request_event.pop("at").endswith("+00:00")
        assert request_event == {"event": "request", "served": 1, "server_ms": 42,
                                 "client": "192.168.1.20", "path": "/recognize"}
    assert [event["event"] for event in events] == ["starting", "refused", *unavailable, "ready", "stopped"]
    also = ["172.20.64.1"] if vm else []
    if vm:
        assert events.pop(2)["address"] == "172.20.70.1"
        assert [bind for bind, _, _ in seen["listeners"]] == ["192.168.1.10", *also]
        # One server, more doors: the same routes and model behind every listener.
        assert all(routes is seen["listeners"][0][1] and engine is seen["listeners"][0][2]
                   for _, routes, engine in seen["listeners"])
        assert seen["shut_down"] == also
    assert sorted(seen["served"]) == sorted(["192.168.1.10", *also])
    assert sorted(seen["server_closed"]) == sorted(["192.168.1.10", *also])
    # Every event carries its UTC time, so a client's fallback can be matched.
    assert all(event.pop("at").endswith("+00:00") for event in events)
    assert events[1] == {"event": "refused", "client": "192.168.1.20", "path": "/recognize", "status": 403,
                         "error": "authentication or clock check failed"}
    assert seen["lifecycle"] == "standalone"
    assert events[2].pop("diagnostics") is diagnostics
    assert events[2].pop("runtime_ports") == [] and events[2].pop("runtime_loopback") is False
    expected_limit = limit or min(16, 3 * recognition_service.DEFAULT_LANES)
    assert events[2].pop("cv_workers") == seen["limit"] == expected_limit
    assert events[2].pop("cv_per_session") == recognition_service.DEFAULT_LANES
    assert events[2] == {"event": "ready", "bind": "192.168.1.10", "also": also, "port": 47631,
                         "clients": ["192.168.1.20"], "threads": 6, "device": "cuda", "projects": ["my-bot"],
                         "template_device": "cpu", "template_note": "no hardware benchmark on this computer yet",
                         "pid": os.getpid(), "priority": "above_normal"}
    assert seen["priority"] == [("above_normal", None), ("above_normal", 4242)]
    assert seen["status"] == {"template_compute": {"policy": "auto", "device": "cpu", "device_maps": 0,
                                                  "devices": [], "maps_by_device": {},
                                                   "processor_maps": 0, "note": events[2]["template_note"]}}
    assert template_compute.active() is None  # the selection ends with the server
    assert seen["engine"] == (["ocr-python"], NeuralOCRExecution(6, "auto"))
    assert seen["server"] == ("192.168.1.10", 47631, clients, b"k" * 48)
    assert seen["prepared"] == "rapidocr_ppocrv6_small" and seen["closed"]
    # Markup recognition shares the listener and the single text model queue.
    assert seen["recognition"] == ({"my-bot": project}, ("rapidocr_ppocrv6_small",))
    assert seen["routes"] == ["/evaluate"] and seen["recognition_closed"]
    assert seen["recognizer"](None, backend="rapidocr_ppocrv6_small", timeout_sec=7)["seen"] == (
        "rapidocr_ppocrv6_small", 7.0)
    # Neither the key nor a path of a published project reaches the event stream.
    assert "k" * 48 not in json.dumps(events) and str(project) not in json.dumps(events)


def test_server_names_a_memory_shortage_once(monkeypatch, capsys):
    from automation_runtime import recognition_lan_server as lan_server

    limit = lan_server.LOW_MEMORY_BYTES
    # Plenty, a shortage that swings around the limit, a recovery, a second shortage.
    samples = iter([limit * 4, limit - 1, limit + 1, limit - 1, limit * 3, limit // 2])
    monkeypatch.setattr(lan_server.system_memory, "available_bytes", lambda: next(samples, None))
    lan_server._watch_memory(SimpleNamespace(wait=lambda seconds: False))
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(row["event"], row["available_mb"]) for row in events] == [("memory_low", 2047), ("memory_low", 1024)]
