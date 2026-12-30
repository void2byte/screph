"""Synthetic reports and native ABI stubs; no Windows device or input calls."""
from types import SimpleNamespace
import threading

import pytest

from screph_input import settings
from screph_input.input_devices.errors import InputEmulationError
from screph_input.input_devices.faker_input import FakerInputInputEmulator
from screph_input.input_devices import faker_input as adapter
from screph_input.input_devices.wrapper import InputEmulatorWrapper
from screph_input.windows_native import faker_input as deployment
from screph_input.windows_native import faker_input_transport as native
from tests.input_safety_test_support import assert_move_dispatch, isolated_input_safety, input_dispatch_ticket


class Api:
    def __init__(self):
        self.live = set()
        self.opened = 0
        self.closed = 0
        self.reports = []
        self.fail_report = None
        self.close_error = None
        self.close_before_error = False

    def enumerate_control_paths(self):
        return ["synthetic-faker"]

    def open_path(self, path):
        self.opened += 1
        handle = 40 + self.opened
        self.live.add(handle)
        return handle

    def write(self, handle, packet):
        assert handle in self.live
        self.reports.append(packet[2:2 + packet[1]])
        if packet[2] == self.fail_report:
            raise native.FakerInputError("synthetic report delivery unconfirmed")

    def close(self, handle):
        self.closed += 1
        if self.close_before_error:
            self.live.remove(handle)
        if self.close_error is not None:
            raise self.close_error
        self.live.remove(handle)


class Deployment:
    def __init__(self):
        self.probes = 0

    def probe(self):
        self.probes += 1
        return native.FakerInputProbe(True, "synthetic ready")

    def cleanup(self):
        pass


def test_faker_move_checks_dispatch_once_per_write(isolated_input_safety):
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    owner = FakerInputInputEmulator(transport=transport, deployment=Deployment())
    try:
        assert_move_dispatch(isolated_input_safety, owner, lambda: len(api.reports))
    finally:
        transport.close()


@pytest.mark.parametrize(("observations", "release_reports", "raises"), [
    ([False], 1, False),
    ([True, False], 2, False),
    ([True, True], 2, True),
])
def test_faker_release_retries_only_mouse_up_and_keeps_unconfirmed_button_owned(
        monkeypatch, observations, release_reports, raises):
    transport = SimpleNamespace(is_open=True, mouse_button=lambda button, pressed: reports.append((button, pressed)))
    reports = []
    owner = FakerInputInputEmulator(transport=transport, deployment=Deployment())
    owner._pressed_mouse_buttons.add(1)
    state = iter(observations)
    monkeypatch.setattr(adapter, "mouse_button_held", lambda button: next(state))
    monkeypatch.setattr(adapter, "_BUTTON_RELEASE_SETTLE_S", 0)
    if raises:
        with pytest.raises(InputEmulationError, match="still down after two release reports"):
            owner.mouse_up("left")
        assert owner._pressed_mouse_buttons == {1}
    else:
        assert owner.mouse_up("left")
        assert not owner._pressed_mouse_buttons
    assert reports == [(1, False)] * release_reports


def configured_owner(transport):
    service = Deployment()
    owner = FakerInputInputEmulator(transport=transport, deployment=service)
    owner.configure(settings.default_input_emulation_settings(), cancel_event=threading.Event())
    owner._pressed_keys.add(128)
    owner._pressed_mouse_buttons.add(1)
    wrapper = InputEmulatorWrapper(faker_input_backend=owner)
    wrapper._active_mode = wrapper._mode_override = "faker_input"
    return owner, wrapper, service


@pytest.mark.parametrize("failed_report", [native.REPORT_ID_KEYBOARD, native.REPORT_ID_RELATIVE_MOUSE])
def test_release_stages_keep_original_owner_and_retry_only_unconfirmed_report(failed_report):
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    transport.key_down("ctrl")
    transport.mouse_button("left", True)
    owner, wrapper, service = configured_owner(transport)
    api.reports.clear()
    api.fail_report = failed_report

    for _ in range(2):
        with pytest.raises(InputEmulationError, match="delivery unconfirmed"):
            wrapper.set_connection_mode("serial")
        assert transport.handle == 41 and api.live == {41} and api.closed == 0
        assert owner._pressed_keys == {128} and owner._pressed_mouse_buttons == {1}
        with pytest.raises(InputEmulationError, match="cleanup is still pending"):
            owner.initialize()
        with pytest.raises(native.FakerInputError):
            transport.key_down("a")
    assert service.probes == 0
    assert [report[0] for report in api.reports].count(failed_report) == 2
    assert [report[0] for report in api.reports].count(4 - failed_report) == 1
    # A later request cannot downgrade an already required release.
    with pytest.raises(native.FakerInputError, match="delivery unconfirmed"):
        transport.close(send_release=False)
    api.fail_report = None
    wrapper.set_connection_mode("serial")
    assert api.closed == 1 and not api.live and transport.cleanup_complete
    assert not owner._pressed_keys and not owner._pressed_mouse_buttons
    assert wrapper.current_connection_mode() == "serial"


@pytest.mark.parametrize("close_before_error", [False, True])
def test_unknown_native_close_is_sticky_and_does_not_allow_backend_switch(close_before_error):
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    transport.key_down("ctrl")
    owner, wrapper, _service = configured_owner(transport)
    api.reports.clear()
    api.close_error = RuntimeError("unknown native close outcome")
    api.close_before_error = close_before_error
    for _ in range(3):
        with pytest.raises(InputEmulationError, match="unknown native close outcome"):
            wrapper.set_connection_mode("serial")
        assert transport.handle == 41 and owner.transport is transport
        assert not transport.cleanup_complete and api.closed == 1
        with pytest.raises(native.FakerInputError, match="cleanup is still pending"):
            transport.open()
    assert len(api.reports) == 2
    assert owner._pressed_keys == {128}
    assert api.live == (set() if close_before_error else {41})


def test_proven_pre_effect_close_error_allows_original_handle_retry_then_explicit_reopen():
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    api.close_error = native.FakerInputHandleRetainedError("known close not dispatched")
    with pytest.raises(native.FakerInputHandleRetainedError):
        transport.close()
    assert transport.handle == 41 and api.closed == 1
    api.close_error = None
    transport.close(send_release=False)
    assert api.closed == 2 and len(api.reports) == 2 and transport.cleanup_complete
    for effect in (lambda: transport.key_down("a"), transport.release_all,
                   lambda: transport.move_relative(1, 1), lambda: transport.scroll(1)):
        with pytest.raises(native.FakerInputError):
            effect()
    assert api.opened == 1
    transport.open()
    assert transport.handle == 42 and transport.is_open
    transport.close()


def test_new_action_invalidates_previous_release_proof():
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    transport.release_all()
    transport.key_down("ctrl")
    transport.mouse_button("left", True)
    api.reports.clear()
    transport.close()
    assert api.reports == [bytes([1, 0, 0, 0, 0, 0, 0, 0, 0]), bytes([3, 0, 0, 0, 0, 0, 0, 0])]


@pytest.mark.parametrize("kind", ["key_down", "key_up", "mouse_down", "mouse_up"])
def test_uncertain_action_retains_attempted_held_state_and_closes_admission(kind):
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    if kind.endswith("up"):
        transport.key_down("ctrl") if kind == "key_up" else transport.mouse_button("left", True)
    api.fail_report = 1 if kind.startswith("key") else 3
    with pytest.raises(native.FakerInputError, match="delivery unconfirmed"):
        if kind == "key_down":
            transport.key_down("ctrl")
        elif kind == "key_up":
            transport.key_up("ctrl")
        else:
            transport.mouse_button("left", kind == "mouse_down")
    assert transport._pressed_keys if kind.startswith("key") else transport._buttons
    with pytest.raises(native.FakerInputError):
        transport.key_down("a")
    api.fail_report = None
    transport.close()
    assert transport.cleanup_complete


class NativeFunction:
    def __init__(self, result=1):
        self.result = result
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class NativeDll:
    def __init__(self):
        self.functions = {}

    def __getattr__(self, name):
        return self.functions.setdefault(name, NativeFunction())


def native_api(monkeypatch, *, close_result):
    dlls = {name: NativeDll() for name in ("setupapi", "hid", "kernel32")}
    monkeypatch.setattr(native.ctypes, "WinDLL", lambda name, **_kw: dlls[name])
    api = native.WindowsHidApi()
    api.kernel32.CreateFileW.result = 71
    api.kernel32.CloseHandle.result = close_result
    return api


@pytest.mark.parametrize("winerror", [0, 5, 6])
def test_native_false_close_retains_error_handle_and_abi_without_numeric_retry(monkeypatch, winerror):
    api = native_api(monkeypatch, close_result=0)
    monkeypatch.setattr(native.ctypes, "get_last_error", lambda: winerror)
    handle = api.open_path("synthetic-native-path")
    assert api.kernel32.CloseHandle.argtypes == (native.wintypes.HANDLE,)
    assert api.kernel32.CloseHandle.restype is native.wintypes.BOOL
    for _ in range(2):
        with pytest.raises(native.FakerInputError) as failure:
            api.close(handle)
        assert failure.value.winerror == winerror and failure.value.cleanup_owner is api
    assert api._owned_handles == {71}
    assert len(api.kernel32.CloseHandle.calls) == 1
    with pytest.raises(native.FakerInputError):
        api.open_path("must-not-open")
    assert len(api.kernel32.CreateFileW.calls) == 1


def test_discovery_close_failure_retains_native_api_through_deployment_and_blocks_reprobe(monkeypatch):
    api = native_api(monkeypatch, close_result=0)
    monkeypatch.setattr(native.ctypes, "get_last_error", lambda: 6)
    monkeypatch.setattr(api, "_all_hid_paths", lambda: ["first", "must-not-open"])
    monkeypatch.setattr(api, "_identity_and_caps", lambda handle: (
        SimpleNamespace(VendorID=native.FAKER_INPUT_VENDOR_ID, ProductID=native.FAKER_INPUT_PRODUCT_ID),
        SimpleNamespace(UsagePage=native.FAKER_INPUT_VENDOR_USAGE_PAGE,
                        Usage=native.FAKER_INPUT_CONTROL_USAGE, OutputReportByteLength=native.CONTROL_REPORT_SIZE)))
    transport = native.FakerInputTransport(api)
    probes = []
    def probe():
        probes.append(True)
        return deployment.probe_faker_input_standard_stack(control_probe=transport.probe)
    manager = deployment.FakerInputDeploymentManager(driver_probe=probe)
    for _ in range(2):
        with pytest.raises(native.FakerInputError):
            manager.probe()
    assert manager._probe_cleanup_owner is transport and transport.api is api
    assert transport.handle is None and not transport.cleanup_complete
    with pytest.raises(native.FakerInputError):
        manager.cleanup()
    with pytest.raises(native.FakerInputError):
        transport.open()
    assert len(probes) == 1
    assert api._owned_handles == {71} and len(api.kernel32.CreateFileW.calls) == 1
    assert len(api.kernel32.CloseHandle.calls) == 1


def test_initialization_error_preserves_primary_and_cleanup_owner(monkeypatch):
    api = Api()
    transport = native.FakerInputTransport(api)
    owner = FakerInputInputEmulator(transport=transport, deployment=Deployment())
    owner.configure(settings.default_input_emulation_settings(), cancel_event=threading.Event())
    monkeypatch.setattr(owner, "_apply_runtime_settings", lambda *_args: None)
    primary = ValueError("synthetic missing mouse tracks")
    monkeypatch.setattr(owner, "_load_mouse_tracks", lambda: (_ for _ in ()).throw(primary))
    api.close_error = native.FakerInputHandleRetainedError("known close not dispatched")
    with pytest.raises(InputEmulationError) as failure:
        owner.initialize()
    assert failure.value.__cause__ is primary
    assert failure.value.cleanup_owner is owner and failure.value.cleanup_error is not None
    assert owner.transport is transport and transport.handle == 41
    api.close_error = None
    owner.cleanup()
    assert transport.cleanup_complete


def test_lab_cleanup_failure_blocks_new_probe_and_preserves_exact_transport():
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    service = Deployment()
    owner = deployment.FakerInputBackend(transport=transport, deployment=service, api=object())
    owner._connected = True
    api.close_error = native.FakerInputHandleRetainedError("known close not dispatched")
    with pytest.raises(native.FakerInputError):
        owner.cleanup()
    for action in (owner.initialize, owner.probe, owner.stop_input):
        with pytest.raises(native.FakerInputError, match="cleanup is still pending"):
            action()
    assert service.probes == 0 and owner.transport is transport and transport.handle == 41
    api.close_error = None
    owner.cleanup()
    assert transport.cleanup_complete


def test_device_listing_retains_probe_handle_until_its_original_owner_cleans_up():
    api = Api()
    transport = native.FakerInputTransport(api)
    owner = FakerInputInputEmulator(transport=transport, deployment=Deployment())
    api.close_error = native.FakerInputHandleRetainedError("known close not dispatched")
    with pytest.raises(native.FakerInputHandleRetainedError) as failure:
        owner.available_devices()
    assert failure.value.cleanup_owner is transport and transport.handle == 41
    with pytest.raises(native.FakerInputError, match="cleanup is still pending"):
        owner.available_devices()
    assert api.opened == 1
    api.close_error = None
    owner.cleanup()
    assert transport.cleanup_complete
    assert api.reports == []


@pytest.mark.parametrize("phase", ["open", "write"])
def test_reentrant_close_revokes_admission_without_closing_active_native_io(phase):
    api = Api()
    transport = native.FakerInputTransport(api)
    attempts = []
    def request_close():
        with pytest.raises(native.FakerInputError, match="native I/O is active"):
            transport.close()
        attempts.append(True)
        assert api.closed == 0
    if phase == "open":
        original_open = api.open_path
        def open_path(path):
            handle = original_open(path)
            request_close()
            return handle
        api.open_path = open_path
        with pytest.raises(native.FakerInputError, match="requested during open"):
            transport.open()
    else:
        transport.open()
        original_write = api.write
        def write(handle, packet):
            original_write(handle, packet)
            request_close()
        api.write = write
        transport.key_down("ctrl")
        api.write = original_write
    assert attempts == [True] and transport.handle == 41 and not transport.is_open
    assert not transport.cleanup_complete
    transport.close()
    assert api.closed == 1 and transport.cleanup_complete


def test_waiting_close_revokes_empty_transport_before_explicit_open_without_false_cleanup():
    api = Api()
    transport = native.FakerInputTransport(api)
    waiting = threading.Event()
    lock = threading.RLock()
    failures = []
    class ObservedLock:
        def __enter__(self):
            if threading.current_thread().name == "synthetic-blocked-close":
                waiting.set()
            lock.acquire()
        def __exit__(self, *args):
            lock.release()
    transport._lock = ObservedLock()
    def close():
        try:
            transport.close()
        except BaseException as error:
            failures.append(error)
    worker = threading.Thread(target=close, name="synthetic-blocked-close")
    try:
        with transport._lock:
            worker.start()
            assert waiting.wait(2)
            assert transport._closing and not transport.cleanup_complete
            with pytest.raises(native.FakerInputError, match="cleanup is still pending"):
                transport.open()
            assert api.opened == 0 and transport._closing
    finally:
        worker.join(timeout=2)
    assert not worker.is_alive() and not failures and transport.cleanup_complete
    transport.open()
    assert api.opened == 1 and transport.is_open
    transport.close()


def test_interrupted_native_close_is_sticky_without_second_numeric_close():
    api = Api()
    transport = native.FakerInputTransport(api)
    transport.open()
    api.close_error = KeyboardInterrupt("interrupted close")
    for _ in range(2):
        with pytest.raises(KeyboardInterrupt, match="interrupted close"):
            transport.close()
    assert transport.handle == 41 and api.closed == 1 and not transport.cleanup_complete


def test_temporary_prepare_failure_exposes_original_probe_cleanup_owner_without_install():
    api = Api()
    probe_transport = native.FakerInputTransport(api)
    api.close_error = native.FakerInputHandleRetainedError("known probe close not dispatched")
    manager = deployment.FakerInputDeploymentManager(driver_probe=probe_transport.probe)
    owner = FakerInputInputEmulator(deployment=manager)
    with pytest.raises(InputEmulationError) as failure:
        owner.prepare()
    assert failure.value.cleanup_owner is owner
    assert manager._probe_cleanup_owner is probe_transport and probe_transport.handle == 41
    with pytest.raises(InputEmulationError, match="cleanup is still pending"):
        owner.prepare()
    assert api.opened == 1 and not api.reports
    api.close_error = None
    owner.cleanup()
    assert probe_transport.cleanup_complete and not api.reports


def test_interrupted_discovery_close_adopts_original_api_and_cannot_report_cleanup(monkeypatch):
    api = native_api(monkeypatch, close_result=1)
    monkeypatch.setattr(api, "_all_hid_paths", lambda: ["first", "must-not-open"])
    monkeypatch.setattr(api, "_identity_and_caps", lambda handle: (
        SimpleNamespace(VendorID=0, ProductID=0), SimpleNamespace()))
    interrupted = KeyboardInterrupt("interrupted discovery close")
    closes = []
    def close(handle):
        closes.append(handle)
        raise interrupted
    api.kernel32.CloseHandle = close
    transport = native.FakerInputTransport(api)
    manager = deployment.FakerInputDeploymentManager(driver_probe=transport.probe)
    with pytest.raises(KeyboardInterrupt) as failure:
        manager.probe()
    assert failure.value is interrupted and failure.value.cleanup_owner is transport
    assert transport._discovery_cleanup_owner is api and manager._probe_cleanup_owner is transport
    assert transport.handle is None and api._owned_handles == {71}
    for action in (transport.close, manager.cleanup):
        with pytest.raises(KeyboardInterrupt) as retry:
            action()
        assert retry.value is interrupted and not transport.cleanup_complete
    assert len(api.kernel32.CreateFileW.calls) == 1
    assert closes == [71]
