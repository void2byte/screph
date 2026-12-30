
from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket
"""Cached feature ACK regressions use an asynchronous fake firmware mailbox."""
import pytest

from screph_input.input_devices import hid_transport as hid
from tests.test_input_emulation_hid_runtime import _FakeHidModule, _FakeHidDevice


def ack(sequence, command, *, status=hid.STATUS_OK):
    payload = bytearray(hid.REPORT_SIZE)
    payload[0:5] = bytes((hid.RESPONSE_MAGIC, hid.PROTOCOL_VERSION, sequence, status, command))
    payload[5] = 0x1F
    payload[-1] = hid._crc8(payload[:-1])
    return bytes(payload)


class Clock:
    def __init__(self):
        self.value = 0.0
    def monotonic(self):
        return self.value
    perf_counter = monotonic  # The exchange also keeps a stage clock.
    def sleep(self, seconds):
        self.value += seconds


class CachedFeatureDevice:
    def __init__(self, clock, cache=None, *, delay_reads=2):
        self.clock = clock
        self.cache = bytes(hid.REPORT_SIZE) if cache is None else cache
        self.pending = None
        self.delay_reads, self.pending_reads = delay_reads, 0
        self.get_cost = self.set_cost = 0.0
        self.writes, self.calls = [], []
        self.closed = False
        self.stalled = set()
        self.transform = lambda raw: raw
    def open_path(self, _path):
        self.closed = False
    def set_nonblocking(self, _enabled):
        pass
    def close(self):
        self.closed = True
    def send_feature_report(self, report):
        self.clock.sleep(self.set_cost)
        self.calls.append("SET")
        self.writes.append(bytes(report))
        self.pending_reads = 0
        self.pending = ack(report[3], report[4])
        return len(report)
    def get_feature_report(self, report_id, _size):
        self.clock.sleep(self.get_cost)
        self.calls.append("GET")
        if self.pending is not None:
            self.pending_reads += 1
            if self.pending_reads > self.delay_reads and self.pending[4] not in self.stalled:
                self.cache, self.pending = self.pending, None
        return list(self.transform(bytes([report_id]) + self.cache))


@pytest.fixture
def clock(monkeypatch):
    value = Clock()
    monkeypatch.setattr(hid, "time", value)
    return value


def transport(device, *, feature=True):
    selector = hid.HidDeviceSelector(vendor_id=0x1209, product_id=2, usage_page=1, usage=6,
                                    interface_number=0, control_report_id=3 if feature else 0,
                                    control_method="feature" if feature else "interrupt")
    owner = hid.HidCommandTransport(selector)
    owner._device = device
    return owner


def open_transport(monkeypatch, device):
    owner = transport(device)
    owner._device = None
    module = _FakeHidModule(device=device, usage_page=1, usage=6, interface_number=0)
    monkeypatch.setattr(hid, "_load_hid_module", lambda: module)
    monkeypatch.setattr(owner, "_start_heartbeat", lambda: None)
    owner.open()
    return owner


def _extended_ack(packet, *, limit=9, status=0, micros=84):
    payload = bytearray(packet[1:])
    if not payload[0]:
        return packet
    payload[3] = status
    payload[5] |= hid.CAP_MOVE_LIMIT | hid.CAP_EXECUTION_US
    payload[7] = limit
    payload[8:12] = micros.to_bytes(4, 'little')
    payload[-1] = hid._crc8(payload[:-1])
    return packet[:1] + payload


@pytest.mark.parametrize("advertised,expected", [(None, 5), (5, 5), (9, 9), (127, 9)])
def test_hello_negotiates_one_report_per_free_move_only(clock, monkeypatch, advertised, expected):
    from types import SimpleNamespace
    from screph_input.input_devices.hid_protocol import ArduinoHidInputEmulator
    device = CachedFeatureDevice(clock, delay_reads=0)
    if advertised is not None:
        device.transform = lambda packet: _extended_ack(packet, limit=advertised)
    emulator = ArduinoHidInputEmulator()
    link = emulator.transport = open_transport(monkeypatch, device)
    emulator._windows_mouse_tuning = SimpleNamespace(safe_for_direct_relative_arduino=True, pointer_speed=10)
    assert link.move_limit == emulator.free_move_max_step == expected
    with monkeypatch.context() as win:
        from screph_input.input_devices import hid_protocol
        win.setattr(hid_protocol, 'sys', SimpleNamespace(platform='win32'))
        emulator._windows_mouse_tuning.safe_for_direct_relative_arduino = False
        assert emulator.free_move_max_step == 5
        emulator._windows_mouse_tuning.safe_for_direct_relative_arduino = True
    emulator._pressed_mouse_buttons.add(1)
    assert emulator.free_move_max_step == 5
    emulator._pressed_mouse_buttons.clear()
    link.send_command(hid.COMMAND_MOVE, x=expected)
    assert link.move_totals['firmware_samples'] == int(advertised is not None)
    assert link.move_totals['firmware_us'] == (84 if advertised is not None else 0)
    assert link.move_totals['ack_first'] == 1
    assert link.control_totals['exchanges'] == 1
    link.close(send_release=False)
    assert link.move_limit == emulator.free_move_max_step == 5


@pytest.mark.parametrize("limit", [0, 4, 128, 255])
def test_hello_rejects_an_invalid_advertised_limit(clock, monkeypatch, limit):
    device = CachedFeatureDevice(clock, delay_reads=0)
    device.transform = lambda packet: _extended_ack(packet, limit=limit)
    with pytest.raises(hid.HidTransportError, match="movement limit"):
        open_transport(monkeypatch, device)
    assert device.closed


def test_usb_write_failure_never_confirms_or_retries_move(clock, monkeypatch):
    device = CachedFeatureDevice(clock, delay_reads=0)
    device.transform = _extended_ack
    link = open_transport(monkeypatch, device)
    device.transform = lambda packet: _extended_ack(packet, status=hid.STATUS_USB_WRITE_FAILED, micros=250000)
    with pytest.raises(hid.HidTransportError, match="delivery uncertain"):
        link.send_command(hid.COMMAND_MOVE, x=9)
    assert [r[4] for r in device.writes] == [hid.COMMAND_HELLO, hid.COMMAND_MOVE]
    assert link.move_totals["usb_write_failures"] == 1
    assert link.last_exchange_diagnostic['firmware_us'] == 250000
    assert not link.last_exchange_diagnostic['ack_confirmed'] and link._mailbox is None
    device.transform = _extended_ack
    link.close()


@pytest.mark.parametrize("stale,read_cost,fast,waits", [
    (2, 0, 0, 0), (3, .0001, 1, 0), (4, .0001, 1, 1), (3, .0005, 0, 1)])
def test_bounded_extra_poll_only_for_a_fast_unchanged_move_mailbox(clock, stale, read_cost, fast, waits):
    device = CachedFeatureDevice(clock, ack(2, hid.COMMAND_HELLO), delay_reads=stale)
    device.get_cost = read_cost
    link = transport(device)
    link.send_command(hid.COMMAND_MOVE, x=5)
    totals = link.move_totals
    assert totals["ack_polls"] == stale + 1 and totals['stale_acks'] == stale
    assert totals["fast_repolls"] == fast and totals['stale_waits'] == waits
    assert totals["stale_wait_s"] == pytest.approx(waits * .001)
    assert len(device.writes) == 1


def test_zero_bootstrap_cache_is_not_an_ack_and_hello_is_sent_once(clock, monkeypatch):
    device = CachedFeatureDevice(clock)
    owner = open_transport(monkeypatch, device)
    assert owner.capabilities == 0x1F
    assert device.calls[0:2] == ["GET", "SET"]
    assert len(device.writes) == 1 and device.writes[0][3:5] == bytes((1, hid.COMMAND_HELLO))
    assert device.pending_reads == 3
    owner.close(send_release=False)


@pytest.mark.parametrize("previous_command", [hid.COMMAND_RELEASE_ALL, hid.COMMAND_HELLO])
def test_new_transport_hello_uses_next_cached_sequence_and_waits_for_actual_reply(clock, monkeypatch, previous_command):
    device = CachedFeatureDevice(clock, ack(1, previous_command))
    owner = open_transport(monkeypatch, device)
    assert device.writes[0][3:5] == bytes((2, hid.COMMAND_HELLO))
    assert len(device.writes) == 1 and device.pending_reads == 3
    assert device.cache == ack(2, hid.COMMAND_HELLO)
    owner.close(send_release=False)


def test_clean_close_then_new_owner_keeps_the_persistent_firmware_mailbox(clock, monkeypatch):
    device = CachedFeatureDevice(clock)
    first = open_transport(monkeypatch, device)
    first.close()
    assert device.closed and device.cache == ack(2, hid.COMMAND_RELEASE_ALL)
    second = open_transport(monkeypatch, device)
    assert not device.closed and device.cache == ack(3, hid.COMMAND_HELLO)
    assert [report[4] for report in device.writes] == [hid.COMMAND_HELLO, hid.COMMAND_RELEASE_ALL, hid.COMMAND_HELLO]
    second.close(send_release=False)


@pytest.mark.parametrize("local, cached, expected", [(255, 0, 1), (254, 255, 0), (255, 255, 0)])
def test_wrap_never_reuses_cached_sequence_even_for_same_effect_command(clock, local, cached, expected):
    device = CachedFeatureDevice(clock, ack(cached, 4))
    owner = transport(device)
    owner._sequence = local
    result = owner.send_command(4, key=ord("a"), timeout_ms=30)
    assert result == ack(expected, 4)
    assert device.writes[0][3] == expected and expected != cached
    assert len(device.writes) == 1 and device.pending_reads == 3


@pytest.mark.parametrize("kind", ["crc", "report_id", "version", "magic", "short", "empty"])
def test_invalid_cached_snapshot_cannot_authorize_any_set(clock, kind):
    cached = bytearray(ack(1, hid.COMMAND_RELEASE_ALL))
    if kind == "crc":
        cached[-1] ^= 1
    elif kind == "version":
        cached[1] += 1
    elif kind == "magic":
        cached[0] = 0
    device = CachedFeatureDevice(clock, bytes(cached))
    if kind == "report_id":
        device.transform = lambda raw: bytes([9]) + raw[1:]
    elif kind == "short":
        device.transform = lambda raw: raw[:10]
    elif kind == "empty":
        device.transform = lambda raw: b""
    with pytest.raises(hid.HidTransportError, match="Timed out"):
        transport(device).send_command(4, timeout_ms=20)
    assert device.writes == [] and clock.value <= .025


def test_transient_corrupt_snapshot_must_become_valid_before_single_set(clock):
    device = CachedFeatureDevice(clock, ack(7, hid.COMMAND_RELEASE_ALL))
    reads = 0
    def transform(raw):
        nonlocal reads
        reads += 1
        return raw[:-1] + bytes([raw[-1] ^ 1]) if reads == 1 else raw
    device.transform = transform
    transport(device).send_command(4, timeout_ms=30)
    assert device.calls[:3] == ["GET", "GET", "SET"] and len(device.writes) == 1


@pytest.mark.parametrize("kind", ["crc", "report_id"])
def test_invalid_polled_ack_never_confirms_effect_but_correct_reply_can_follow(clock, kind):
    device = CachedFeatureDevice(clock, ack(1, hid.COMMAND_RELEASE_ALL), delay_reads=0)
    bad_once = True
    def transform(raw):
        nonlocal bad_once
        if device.writes and bad_once:
            bad_once = False
            return raw[:-1] + bytes([raw[-1] ^ 1]) if kind == "crc" else bytes([9]) + raw[1:]
        return raw
    device.transform = transform
    result = transport(device).send_command(4, timeout_ms=30)
    assert result == ack(2, 4) and len(device.writes) == 1 and device.calls.count("GET") == 3


def test_same_sequence_wrong_command_is_still_an_error_for_feature_control(clock):
    device = CachedFeatureDevice(clock, ack(9, hid.COMMAND_HELLO), delay_reads=0)
    device.transform = lambda raw: bytes([3]) + ack(device.writes[0][3], hid.COMMAND_RELEASE_ALL) if device.writes else raw
    with pytest.raises(hid.HidTransportError, match="ACK command mismatch"):
        transport(device).send_command(4, timeout_ms=30)
    assert len(device.writes) == 1


def test_interrupt_same_sequence_wrong_command_keeps_original_error():
    device = _FakeHidDevice()
    write = device.write
    def wrong_ack(report):
        size = write(report)
        device.pending_response = ack(report[3], hid.COMMAND_RELEASE_ALL)
        return size
    device.write = wrong_ack
    with pytest.raises(hid.HidTransportError, match="ACK command mismatch"):
        transport(device, feature=False).send_command(4, timeout_ms=30)
    assert len(device.writes) == 1


def test_current_nonzero_status_is_not_treated_as_stale_cache(clock):
    device = CachedFeatureDevice(clock, ack(9, hid.COMMAND_HELLO), delay_reads=0)
    device.transform = lambda raw: bytes([3]) + ack(device.writes[0][3], 4, status=2) if device.writes else raw
    with pytest.raises(hid.HidTransportError, match="failed with status 2"):
        transport(device).send_command(4, timeout_ms=30)
    assert len(device.writes) == 1


@pytest.mark.parametrize("get_cost,set_cost,writes", [(.021, 0, 0), (.006, .015, 1), (.009, .005, 1)])
def test_one_deadline_includes_snapshot_set_and_late_successful_get(clock, get_cost, set_cost, writes):
    device = CachedFeatureDevice(clock, ack(9, hid.COMMAND_HELLO), delay_reads=0)
    device.get_cost, device.set_cost = get_cost, set_cost
    with pytest.raises(hid.HidTransportError, match="Timed out"):
        transport(device).send_command(4, timeout_ms=20)
    assert len(device.writes) == writes


def test_missing_new_ack_times_out_without_repeating_effect_set(clock):
    device = CachedFeatureDevice(clock, ack(1, 4))
    device.stalled.add(4)
    with pytest.raises(hid.HidTransportError, match="Timed out"):
        transport(device).send_command(4, timeout_ms=20)
    assert len(device.writes) == 1 and device.writes[0][3] != 1
    assert .02 <= clock.value <= .025


@pytest.mark.parametrize("phase", ["snapshot", "set"])
def test_native_error_is_propagated_without_an_effect_retry(clock, phase):
    device = CachedFeatureDevice(clock)
    original = OSError("synthetic native disconnect")
    def fail(*_args):
        raise original
    if phase == "snapshot":
        device.get_feature_report = fail
    else:
        send = device.send_feature_report
        def failing_set(report):
            send(report)
            raise original
        device.send_feature_report = failing_set
    with pytest.raises(OSError) as result:
        transport(device).send_command(4, timeout_ms=30)
    assert result.value is original and len(device.writes) == int(phase == "set")


def test_feature_release_timeout_keeps_owner_until_explicit_cleanup_retry(clock, monkeypatch):
    device = CachedFeatureDevice(clock)
    owner = open_transport(monkeypatch, device)
    device.stalled.add(hid.COMMAND_RELEASE_ALL)
    with pytest.raises(hid.HidTransportError, match="cleanup failed"):
        owner.close()
    assert owner._device is device and not device.closed
    assert owner._release_required and not owner._release_confirmed
    with pytest.raises(hid.HidTransportError, match="closing"):
        owner.send_command(4)
    device.stalled.clear()
    owner.close()
    assert device.closed and owner._device is None and owner._release_confirmed
    assert [report[4] for report in device.writes] == [hid.COMMAND_HELLO, hid.COMMAND_RELEASE_ALL, hid.COMMAND_RELEASE_ALL]
