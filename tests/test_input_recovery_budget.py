"""Fake HID mailbox and recovery facade; never loads hidapi or native input."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from screph_input.input_devices import hid_transport as hid
from screph_input.input_devices.actions import InputActions
from screph_input.settings import default_input_emulation_settings
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.settings_schema import ACK_TIMEOUT_SPEC


class FakeDevice:
    def __init__(self, clock, *, latency=.15, close_fails=False):
        self.clock = clock; self.latency = latency; self.close_fails = close_fails
        self.reply = bytes(hid.REPORT_SIZE)
        self.commands = []; self.closed = False
    def get_feature_report(self, report_id, size):
        self.clock[0] += self.latency
        return bytes([report_id]) + self.reply
    def send_feature_report(self, packet):
        command = packet[1:]
        self.commands.append(command[3])
        reply = bytearray(hid.REPORT_SIZE)
        reply[0] = hid.RESPONSE_MAGIC; reply[1] = hid.PROTOCOL_VERSION
        reply[2] = command[2]; reply[3] = 0; reply[4] = command[3]
        reply[-1] = hid._crc8(reply[:-1]); self.reply = bytes(reply)
        return len(packet)
    def close(self):
        if self.close_fails: raise RuntimeError('native disposal unknown')
        self.closed = True


@pytest.fixture
def fake(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(hid, 'time', SimpleNamespace(monotonic=lambda:clock[0],
        perf_counter=lambda:clock[0], sleep=lambda delay:clock.__setitem__(0,clock[0]+delay)))
    selector = hid.HidDeviceSelector(0x1209,2,1,6,'SCH',0,3,'feature')
    device = FakeDevice(clock)
    transport = hid.HidCommandTransport(selector)
    transport._device = device; transport.device_path_hex = b'exact-fixture'.hex()
    return transport, device


def test_250ms_late_ack_is_unknown_and_retains_owner(fake):
    transport, device = fake
    with pytest.raises(hid.HidTransportError, match='cleanup failed'):
        transport.close()
    proof = transport.cleanup_receipt()
    assert proof['release']['stage'] == 'ack_poll' and proof['release']['set_attempted'] is True
    assert proof['release']['elapsed_ms'] == pytest.approx(300)
    assert proof['release_confirmed'] is False and proof['native_closed'] is False
    assert device.commands == [hid.COMMAND_RELEASE_ALL] and not device.closed
    # Explicit safety cleanup retry on the same retained owner, not action replay.
    transport.ack_timeout_multiplier = 3
    transport.close()
    assert transport.cleanup_receipt()['release_confirmed'] and device.closed


def test_scaled_release_ack_and_native_close_are_separate_proofs(fake):
    transport, device = fake
    transport.ack_timeout_multiplier = 3
    transport.close()
    proof = transport.cleanup_receipt()
    assert proof['release']['timeout_ms'] == 750 and proof['release']['ack_confirmed'] is True
    assert proof['release_confirmed'] and proof['native_closed'] and proof['heartbeat_stopped']
    assert device.commands == [hid.COMMAND_RELEASE_ALL]


def test_failed_native_close_never_becomes_confirmed_noop(fake):
    transport, device = fake
    transport.ack_timeout_multiplier = 3; device.close_fails = True
    for _ in range(2):
        with pytest.raises(hid.HidTransportError): transport.close()
    assert transport.cleanup_receipt()['release_confirmed']
    assert not transport.cleanup_receipt()['native_closed']
    assert device.commands == [hid.COMMAND_RELEASE_ALL]


@pytest.mark.parametrize('value', [False,0,7,float('inf'),float('nan')])
def test_ack_setting_rejects_unbounded_values(value):
    with pytest.raises(Exception): ACK_TIMEOUT_SPEC.validate(value)


def recovery_fixture(fake, monkeypatch):
    transport, device = fake; transport.ack_timeout_multiplier = 3
    settings = default_input_emulation_settings()
    settings.update(connection_mode='hid',hid_vendor_id=0x1209,hid_product_id=2,hid_usage_page=1,
        hid_usage=6,hid_serial_number='SCH',hid_interface_number=0,hid_control_report_id=3,hid_control_method='feature')
    seen=[]
    backend = SimpleNamespace(transport=transport,open_release_recovery=lambda identity:seen.append('release_only_open'))
    @contextmanager
    def action(cancel):
        assert cancel.is_set()
        seen.append('settings_snapshot'); yield backend, settings
    wrapper = SimpleNamespace(cleanup=lambda:transport.close(), action=action)
    owner = InputActions(emulator=wrapper)
    monkeypatch.setattr(owner, '_action', lambda *_:pytest.fail('Recovery must not arm ordinary input'))
    monkeypatch.setattr(hid, 'resolve_hid_control_device', lambda _: {'path': b'exact-fixture'})
    identity = dict(selector=list(transport.selector.signature),device_path_hex=transport.device_path_hex)
    admission = dict(previous_process_exited=True,parallel_producers_absent=True,
                     previous_process_identity=dict(pid=123,created_at=100))
    return owner, identity, admission, seen


def test_recovery_uses_selected_device_release_only_without_arming(fake,monkeypatch):
    owner, identity, admission, seen = recovery_fixture(fake,monkeypatch)
    receipt = owner.recover_held_input(expected_device=identity, before_connect=lambda:admission)
    assert seen == ['settings_snapshot','release_only_open']
    assert receipt['cleanup_complete'] and receipt['transport']['release_confirmed']
    assert owner.recovery_cleanup_receipt()['cleanup_complete'] is True
    assert fake[1].commands == [hid.COMMAND_RELEASE_ALL]
    assert owner.input_receiving is False


def test_recovery_rejects_parallel_producer_before_connect(fake,monkeypatch):
    owner, identity, admission, seen = recovery_fixture(fake,monkeypatch)
    # No transport has actually been opened at this boundary in production.
    fake[0]._device = None
    admission['parallel_producers_absent'] = False
    with pytest.raises(Exception, match='exclusive'):
        owner.recover_held_input(expected_device=identity, before_connect=lambda:admission)
    assert seen == ['settings_snapshot'] and not fake[1].commands


def test_recovery_rejects_changed_device_before_connect(fake,monkeypatch):
    owner, identity, admission, seen = recovery_fixture(fake,monkeypatch)
    fake[0]._device = None
    identity['device_path_hex'] = b'other'.hex()
    with pytest.raises(Exception, match='identity'):
        owner.recover_held_input(expected_device=identity, before_connect=lambda:admission)
    assert seen == ['settings_snapshot'] and not fake[1].commands


def test_latched_release_preserves_generation_and_blocks_ordinary_input(fake,monkeypatch):
    from screph_input.input_devices.emergency import InputSafetyCoordinator
    from screph_input.input_devices.errors import InputCancelled
    owner, identity, admission, seen = recovery_fixture(fake,monkeypatch)
    safety=InputSafetyCoordinator(); safety.latch('operator_stop')
    owner._safety=safety
    before=safety.status()
    receipt=owner.recover_held_input(expected_device=identity,before_connect=lambda:admission)
    after=safety.status()
    assert receipt['cleanup_complete'] and after.state=='latched' and after.generation==before.generation
    assert after.platform_status=='not_started' and after.active_clients==0 and not after.armed
    with pytest.raises(InputCancelled):owner._check()


def test_release_only_transport_rejects_move_key_click_and_bootloader(fake):
    transport, device=fake
    transport.release_only=True
    for command in (1,2,3,4,5,6,7,hid.COMMAND_ENTER_BOOTLOADER):
        with pytest.raises(hid.HidTransportError,match='Release-only'):
            transport.send_command(command)
    assert not device.commands


def test_safety_startup_budget_keeps_default_and_finite_validation():
    from screph_input.safety_ui import WindowsInputSafetyHost
    assert WindowsInputSafetyHost(None).startup_timeout_s==5
    assert WindowsInputSafetyHost(None,startup_timeout_s=15).startup_timeout_s==15
    assert WindowsInputSafetyHost(None,startup_timeout_s=600).startup_timeout_s==600
    for invalid in (True,0,4,601,float('inf')):
        with pytest.raises(Exception):WindowsInputSafetyHost(None,startup_timeout_s=invalid)
