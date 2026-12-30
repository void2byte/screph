"""Driverless vendor-HID command transport for the Leonardo input bridge."""

from __future__ import annotations

import logging
import struct
import threading
import time
from dataclasses import dataclass
from typing import Any

from .protocol import DIRECT_MOVE_MAX_STEP, HID_REPORT_MAX_MOVE_STEP

logger = logging.getLogger("ArduinoHidTransport")

REPORT_SIZE = 32
REQUEST_MAGIC = 0xA7
RESPONSE_MAGIC = 0x7A
PROTOCOL_VERSION = 1

COMMAND_HELLO = 0xF0
COMMAND_HEARTBEAT = 0xF1
COMMAND_RELEASE_ALL = 0xF2
COMMAND_ENTER_BOOTLOADER = 0xF3

STATUS_OK = 0
STATUS_USB_WRITE_FAILED = 4
CAP_MOVE_LIMIT = 0x0020
CAP_EXECUTION_US = 0x0040
DEFAULT_ACK_TIMEOUT_MS = 500
HEARTBEAT_INTERVAL_SECONDS = 0.5
COMMAND_MOVE = 0
# Inside a stream of movement reports the mailbox is known: it holds the ACK this
# handle confirmed a few milliseconds ago. Older knowledge is read again.
FEATURE_MAILBOX_REUSE_SECONDS = 0.05
# The firmware answers within about a millisecond of SET. A GET_REPORT blocks for
# a USB frame fraction by itself, so the first re-reads need no extra sleep.
FEATURE_IMMEDIATE_REPOLLS = 2
FEATURE_FAST_POLL_WINDOW_S = 0.001


class HidTransportError(RuntimeError):
    """Raised when the vendor-HID control channel is unavailable or invalid."""


@dataclass(frozen=True)
class HidDeviceSelector:
    vendor_id: int
    product_id: int
    usage_page: int
    usage: int
    serial_number: str = ""
    interface_number: int = 3
    control_report_id: int = 0
    control_method: str = "interrupt"

    @classmethod
    def from_settings(cls, settings):
        def number(name, default=None):
            value = settings.get(name, default)
            return int(value, 0) if isinstance(value, str) else int(value)
        return cls(
            vendor_id=number("hid_vendor_id"),
            product_id=number("hid_product_id"),
            usage_page=number("hid_usage_page"),
            usage=number("hid_usage"),
            serial_number=str(settings.get("hid_serial_number", "")).strip(),
            interface_number=number("hid_interface_number", 3),
            control_report_id=number("hid_control_report_id", 0),
            control_method=str(settings.get("hid_control_method", "interrupt")).strip().lower(),
        )

    @property
    def signature(self) -> tuple[int, int, int, int, str, int, int, str]:
        return (
            self.vendor_id,
            self.product_id,
            self.usage_page,
            self.usage,
            self.serial_number,
            self.interface_number,
            self.control_report_id,
            self.control_method,
        )


def _load_hid_module():
    try:
        import hid
    except ImportError as exc:
        raise HidTransportError(
            "Arduino HID mode requires the 'hidapi' Python package"
        ) from exc
    return hid


def _crc8_table() -> bytes:
    table = bytearray(256)
    for index in range(256):
        crc = index
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
        table[index] = crc
    return bytes(table)


_CRC8_TABLE = _crc8_table()


def _crc8(data: bytes) -> int:
    # Same polynomial 0x07, initial value 0; one lookup per byte instead of
    # eight interpreted shifts (three frames are checked per exchange).
    crc = 0
    table = _CRC8_TABLE
    for value in data:
        crc = table[crc ^ value]
    return crc


def _response_payload(raw: bytes, report_id: int) -> bytes | None:
    if len(raw) == REPORT_SIZE + 1:
        if raw[0] != report_id:
            logger.debug("Ignoring Arduino HID response report ID=%s; expected=%s", raw[0], report_id)
            return None
        raw = raw[1:]
    if len(raw) != REPORT_SIZE:
        if raw:
            logger.warning("Ignoring malformed Arduino HID response length=%s", len(raw))
        return None
    return raw


def _valid_ack(payload: bytes) -> bool:
    if payload[0] != RESPONSE_MAGIC or payload[1] != PROTOCOL_VERSION:
        return False
    if payload[-1] != _crc8(payload[:-1]):
        logger.warning("Ignoring Arduino HID response with invalid CRC")
        return False
    return True


def enumerate_hid_control_devices(
    vendor_id: int = 0,
    product_id: int = 0,
) -> list[dict[str, Any]]:
    """Return HID metadata without opening keyboard or mouse collections."""
    hid = _load_hid_module()
    devices = hid.enumerate(vendor_id, product_id)
    return [dict(item) for item in devices]


def _matches_control_collection(
    item: dict[str, Any], selector: HidDeviceSelector
) -> bool:
    if (
        selector.serial_number
        and str(item.get("serial_number") or "") != selector.serial_number
    ):
        return False

    usage_page = int(item.get("usage_page") or 0)
    usage = int(item.get("usage") or 0)
    if usage_page or usage:
        return usage_page == selector.usage_page and usage == selector.usage

    raw_interface_number = item.get("interface_number", -1)
    interface_number = (
        -1 if raw_interface_number is None else int(raw_interface_number)
    )
    return interface_number == selector.interface_number


def resolve_hid_control_device(selector: HidDeviceSelector) -> dict[str, Any]:
    """Resolve exactly the collection that open() will use, without opening it."""
    if selector.control_method not in {"interrupt", "feature"}:
        raise HidTransportError(f"Unsupported HID control method: {selector.control_method!r}")
    candidates = [
        item for item in enumerate_hid_control_devices(selector.vendor_id, selector.product_id)
        if _matches_control_collection(item, selector)
    ]
    if not candidates:
        raise HidTransportError(
            "Configured HID control collection was not found: "
            f"VID={selector.vendor_id:04X} PID={selector.product_id:04X} "
            f"usage={selector.usage_page:04X}:{selector.usage:04X} serial={selector.serial_number!r}"
        )
    if len(candidates) != 1:
        raise HidTransportError("Multiple HID bridges match the settings; select a unique device serial number")
    return candidates[0]


class HidCommandTransport:
    """Synchronous command/ACK transport with a watchdog heartbeat."""

    def __init__(self, selector: HidDeviceSelector, *, ack_timeout_multiplier=1.0,
                 release_only=False, expected_path_hex=None) -> None:
        from screph_input.timeout_profile import effective_multiplier
        self.ack_timeout_multiplier = float(effective_multiplier(ack_timeout_multiplier))
        self.selector = selector
        if type(release_only) is not bool:
            raise TypeError('release_only must be boolean')
        self.release_only = release_only
        self.expected_path_hex = expected_path_hex
        self.device_path_hex = None
        self.last_exchange_diagnostic = None
        self.release_diagnostic = None
        self._device = None
        self._closing = False
        self._release_required = False
        self._release_confirmed = False
        self._native_close_error: Exception | None = None
        self._sequence = 0
        self._io_lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._last_contact = float("-inf")
        self._mailbox: bytes | None = None
        self._mailbox_at = 0.0
        self.move_totals = self._new_exchange_totals()
        self.control_totals = self._new_exchange_totals()
        self.capabilities = 0
        self.move_limit = HID_REPORT_MAX_MOVE_STEP

    @property
    def is_open(self) -> bool:
        return self._device is not None

    @property
    def is_closing(self) -> bool:
        return self._closing

    def open(self) -> None:
        with self._lifecycle_lock:
            with self._io_lock:
                if self._closing and (self._device is not None or
                        (self._release_required and not self._release_confirmed) or (
                        self._heartbeat_thread is not None and self._heartbeat_thread.is_alive())):
                    raise HidTransportError("Previous Arduino HID cleanup is still pending")
                if self.is_open:
                    return
                if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
                    raise HidTransportError("Previous Arduino HID heartbeat is still stopping")
            try:
                with self._io_lock:
                    self._open_device_locked()
                    self._closing = False
                self._start_heartbeat()
            except Exception as exc:
                try:
                    self.close(send_release=False)
                except Exception as cleanup_error:
                    raise HidTransportError(
                        f"Arduino HID open failed: {exc}; cleanup failed: {cleanup_error}"
                    ) from exc
                raise

    def _open_device_locked(self) -> None:
        if self.selector.control_method not in {"interrupt", "feature"}:
            raise HidTransportError(
                "Unsupported Arduino HID control method: "
                f"{self.selector.control_method!r}"
            )
        hid = _load_hid_module()
        selected = resolve_hid_control_device(self.selector)
        self.device_path_hex = bytes(selected['path']).hex()
        if self.expected_path_hex is not None and self.device_path_hex != self.expected_path_hex:
            raise HidTransportError('Selected HID path changed before opening the device')

        device = hid.device()
        self._device = device
        self._mailbox = None
        self._release_required = self._release_confirmed = False
        device.open_path(selected["path"])
        device.set_nonblocking(0)
        response = self._exchange(COMMAND_HELLO, timeout_ms=1000)
        self.capabilities = response[5] | (response[6] << 8)
        if self.capabilities & CAP_MOVE_LIMIT:
            if not HID_REPORT_MAX_MOVE_STEP <= response[7] <= 127:
                raise HidTransportError(f"Invalid Arduino HID movement limit: {response[7]}")
            self.move_limit = min(response[7], DIRECT_MOVE_MAX_STEP)

    def close(self, *, send_release: bool = True) -> None:
        with self._lifecycle_lock:
            self._closing = True
            self._heartbeat_stop.set()
            errors = []
            # A native handle must not be closed during an in-flight read.
            # A release ACK and native disposal are separate cleanup stages.
            with self._io_lock:
                device = self._device
                if self._native_close_error is not None:
                    # hidapi supplies no supported still-open/disposed receipt
                    # after an exception. A later no-op close is not new proof.
                    errors.append(self._native_close_error)
                elif device is not None:
                    self._release_required |= send_release
                    if self._release_required and not self._release_confirmed:
                        try:
                            self._exchange(COMMAND_RELEASE_ALL, timeout_ms=250)
                        except Exception as exc:
                            errors.append(exc)
                        else:
                            self._release_confirmed = True
                    if not self._release_required or self._release_confirmed:
                        try:
                            device.close()
                        except Exception as exc:
                            self._native_close_error = exc
                            errors.append(exc)
                        else:
                            self._device = None
                            self.capabilities = 0
                            self.move_limit = HID_REPORT_MAX_MOVE_STEP
                elif self._release_required and not self._release_confirmed:
                    errors.append(HidTransportError("Arduino HID held-input release is unconfirmed"))
            try:
                self._stop_heartbeat()
            except Exception as exc:
                errors.append(exc)
            if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
                errors.append(HidTransportError("Arduino HID heartbeat cleanup is still pending"))
            if errors:
                raise HidTransportError("Arduino HID cleanup failed: " + "; ".join(map(str, errors))) from errors[0]

    def send_command(
        self,
        command: int,
        *,
        x: int = 0,
        y: int = 0,
        key: int = 0,
        modifier: int = 0,
        timeout_ms: int = DEFAULT_ACK_TIMEOUT_MS,
    ) -> bytes:
        if self._closing:
            raise HidTransportError("Arduino HID device is closing")
        from .thread_priority import input_pacing_priority
        with input_pacing_priority(), self._io_lock:
            if self._closing:
                raise HidTransportError("Arduino HID device is closing")
            return self._exchange(
                command,
                x=x,
                y=y,
                key=key,
                modifier=modifier,
                timeout_ms=timeout_ms,
            )

    def enter_bootloader(self) -> None:
        with self._lifecycle_lock:
            if self._closing:
                raise HidTransportError("Arduino HID device is closing")
            self._closing = True
            self._heartbeat_stop.set()
            try:
                self._exchange(COMMAND_ENTER_BOOTLOADER, timeout_ms=500)
            except Exception as exc:
                try:
                    self.close(send_release=True)
                except Exception as cleanup_error:
                    raise HidTransportError(
                        f"Arduino HID bootloader command failed: {exc}; cleanup failed: {cleanup_error}"
                    ) from exc
                raise
            else:
                self._release_confirmed = True
                self.close(send_release=False)

    def _start_heartbeat(self) -> None:
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            args=(self._heartbeat_stop,),
            name="arduino-hid-heartbeat",
            daemon=True,
        )
        self._heartbeat_thread.start()

    def _stop_heartbeat(self) -> None:
        self._heartbeat_stop.set()
        thread = self._heartbeat_thread
        if thread is not None and thread.ident is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        if thread is not None and not thread.is_alive():
            self._heartbeat_thread = None

    def _heartbeat_loop(self, stop: threading.Event) -> None:
        from .thread_priority import input_pacing_priority
        with input_pacing_priority():
            self._heartbeat_rounds(stop)

    def _heartbeat_rounds(self, stop: threading.Event) -> None:
        while not stop.wait(HEARTBEAT_INTERVAL_SECONDS):
            try:
                # Every acknowledged frame resets the firmware watchdog. While
                # commands flow, a heartbeat only inserts one more exchange
                # into the trajectory; contacts stay under one second apart.
                if time.monotonic() - self._last_contact < HEARTBEAT_INTERVAL_SECONDS:
                    continue
                with self._io_lock:
                    if stop.is_set() or not self.is_open:
                        return
                    # A queued MOVE may have refreshed the watchdog while we waited.
                    if time.monotonic() - self._last_contact < HEARTBEAT_INTERVAL_SECONDS:
                        continue
                    self._exchange(COMMAND_HEARTBEAT, timeout_ms=250)
            except Exception:
                logger.exception("Arduino HID heartbeat failed")
                return

    @staticmethod
    def _new_exchange_totals() -> dict:
        """Memory-only stage clock of this handle's exchanges; never logged per frame."""
        return dict(exchanges=0, snapshots_reused=0, snapshot_s=0.0, admission_s=0.0, set_s=0.0,
                    ack_s=0.0, ack_polls=0, stale_acks=0, invalid_acks=0,
                    ack_first=0, ack_second=0, ack_third=0, ack_fourth_or_later=0,
                    fast_repolls=0, stale_waits=0, stale_wait_s=0.0, firmware_samples=0,
                    firmware_us=0, usb_write_failures=0)

    @staticmethod
    def _check_ack_deadline(deadline: float, command: int) -> None:
        if time.monotonic() >= deadline:
            raise HidTransportError(
                f"Timed out waiting for Arduino HID ACK for command 0x{command:02X}"
            )

    @staticmethod
    def _feature_poll_wait(deadline: float) -> None:
        time.sleep(min(0.001, max(0.0, deadline - time.monotonic())))

    def _feature_snapshot(self, device, *, report_id: int, command: int,
                          deadline: float) -> bytes | None:
        """Read the mailbox before SET; only zero bootstrap or a valid ACK count.

        GET_REPORT is a cached value, never an event. A sequence different from
        this snapshot is required to distinguish a response to our one SET.
        Consecutive MOVE reports take the snapshot from the ACK this handle has
        just confirmed (see _exchange_once); every other command reads it here.
        """
        read_size = REPORT_SIZE + (1 if report_id else 0)
        while True:
            self._check_ack_deadline(deadline, command)
            raw = bytes(device.get_feature_report(report_id, read_size))
            self._check_ack_deadline(deadline, command)
            payload = _response_payload(raw, report_id)
            if payload is not None:
                # ScrephHID initializes exactly this complete mailbox at boot.
                if payload == bytes(REPORT_SIZE):
                    return None
                if _valid_ack(payload):
                    return payload
            self._feature_poll_wait(deadline)

    def _exchange(
        self, command: int, *, x: int = 0, y: int = 0, key: int = 0,
        modifier: int = 0, timeout_ms: int,
    ) -> bytes:
        """One original exchange with bounded timing evidence; never retry SET."""
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms <= 0:
            raise HidTransportError('Arduino HID ACK timeout must be a positive integer')
        effective = max(1, round(timeout_ms * self.ack_timeout_multiplier))
        started = time.perf_counter()
        with self._io_lock:
            diagnostic = dict(command=command, base_timeout_ms=timeout_ms,
                timeout_ms=effective, multiplier=self.ack_timeout_multiplier,
                stage='admission', set_attempted=False, ack_confirmed=False)
            self.last_exchange_diagnostic = diagnostic
            try:
                result = self._exchange_once(command, x=x, y=y, key=key, modifier=modifier, timeout_ms=effective)
                diagnostic.update(stage='ack_confirmed', ack_confirmed=True)
                self._last_contact = time.monotonic()
                return result
            except BaseException as error:
                diagnostic['error_type'] = type(error).__name__
                error.input_transport_diagnostic = dict(diagnostic)
                raise
            finally:
                diagnostic['elapsed_ms'] = (time.perf_counter() - started) * 1000
                if command == COMMAND_RELEASE_ALL:
                    self.release_diagnostic = dict(diagnostic)

    def cleanup_receipt(self):
        """Release ACK and native/heartbeat disposal are independent facts."""
        return dict(backend='hid', selector=list(self.selector.signature), device_path_hex=self.device_path_hex,
            release_required=self._release_required, release_confirmed=self._release_confirmed,
            native_closed=self._device is None and self._native_close_error is None,
            heartbeat_stopped=self._heartbeat_thread is None or not self._heartbeat_thread.is_alive(),
            release=self.release_diagnostic)

    def _exchange_once(
        self,
        command: int,
        *,
        x: int = 0,
        y: int = 0,
        key: int = 0,
        modifier: int = 0,
        timeout_ms: int,
    ) -> bytes:
        if self.release_only and command not in (COMMAND_HELLO, COMMAND_HEARTBEAT, COMMAND_RELEASE_ALL):
            raise HidTransportError('Release-only recovery cannot dispatch input or firmware commands')
        if isinstance(command, bool) or not isinstance(command, int) or not 0 <= command <= 255:
            raise HidTransportError("Arduino HID command must be an integer byte")
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms <= 0:
            raise HidTransportError("Arduino HID ACK timeout must be a positive integer")
        with self._io_lock:
            device = self._device
            if device is None:
                raise HidTransportError("Arduino HID device is not open")
            # One budget covers snapshot, SET and ACK polling. hidapi control
            # transfers cannot be interrupted here; reject a late native return.
            deadline = time.monotonic() + timeout_ms / 1000.0
            report_id = int(self.selector.control_report_id) & 0xFF
            feature_control = self.selector.control_method == "feature"
            cached = None
            totals = self.move_totals if command == COMMAND_MOVE else self.control_totals
            totals['exchanges'] += 1
            stage_started = time.perf_counter()
            # Unknown again until this exchange is confirmed: a failure leaves
            # no remembered mailbox and the next command reads the device.
            mailbox, self._mailbox = self._mailbox, None
            if feature_control:
                self.last_exchange_diagnostic['stage'] = 'feature_snapshot'
                if (command == COMMAND_MOVE and mailbox is not None and
                        0 <= stage_started - self._mailbox_at <= FEATURE_MAILBOX_REUSE_SECONDS):
                    # One control transfer fewer per trajectory report. The
                    # remembered ACK carries the previous sequence of this same
                    # handle, so the next one still cannot be mistaken for it;
                    # delivery of a MOVE is established by the cursor, not here.
                    cached = mailbox
                    totals['snapshots_reused'] += 1
                else:
                    cached = self._feature_snapshot(device, report_id=report_id,
                                                    command=command, deadline=deadline)
                stage_now = time.perf_counter()
                totals['snapshot_s'] += stage_now - stage_started
                stage_started = stage_now
                if command == COMMAND_HELLO:
                    self._sequence = cached[2] if cached is not None else 0
            self._sequence = (self._sequence + 1) & 0xFF
            if cached is not None and self._sequence == cached[2]:
                self._sequence = (self._sequence + 1) & 0xFF
            sequence = self._sequence
            report = bytearray(REPORT_SIZE)
            report[0] = REQUEST_MAGIC
            report[1] = PROTOCOL_VERSION
            report[2] = sequence
            report[3] = command & 0xFF
            struct.pack_into(
                "<hhHH", report, 4, int(x), int(y), int(key), int(modifier)
            )
            report[-1] = _crc8(bytes(report[:-1]))

            self._check_ack_deadline(deadline, command)
            if command not in (COMMAND_HELLO, COMMAND_HEARTBEAT, COMMAND_RELEASE_ALL, 5, 7):
                from .emergency import check_input_dispatch
                check_input_dispatch()
            stage_now = time.perf_counter()
            totals['admission_s'] += stage_now - stage_started
            stage_started = stage_now
            if feature_control:
                self.last_exchange_diagnostic.update(stage='set_report', set_attempted=True)
                written = int(
                    device.send_feature_report(bytes([report_id]) + bytes(report))
                )
            else:
                self.last_exchange_diagnostic.update(stage='set_report', set_attempted=True)
                written = int(device.write(bytes([report_id]) + bytes(report)))
            if written not in (REPORT_SIZE, REPORT_SIZE + 1):
                raise HidTransportError(
                    "Short Arduino HID "
                    f"{'feature ' if feature_control else ''}write: "
                    f"{written} of {REPORT_SIZE + 1} bytes"
                )

            self._check_ack_deadline(deadline, command)
            self.last_exchange_diagnostic['stage'] = 'ack_poll'
            stage_now = time.perf_counter()
            totals['set_s'] += stage_now - stage_started
            stage_started = stage_now
            read_size = REPORT_SIZE + (1 if report_id else 0)
            stale_polls = 0
            polls = 0
            while True:
                self._check_ack_deadline(deadline, command)
                totals['ack_polls'] += 1
                polls += 1
                if feature_control:
                    raw = bytes(device.get_feature_report(report_id, read_size))
                else:
                    remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
                    raw = bytes(device.read(read_size, remaining_ms))
                self._check_ack_deadline(deadline, command)
                payload = _response_payload(raw, report_id) if raw else None
                # Only a byte-identical, previously CRC-checked snapshot can skip
                # revalidation. Its sequence was excluded above, so it cannot win.
                if payload is None or (payload != cached and not _valid_ack(payload)):
                    totals['invalid_acks'] += 1
                    if feature_control:
                        self._feature_poll_wait(deadline)
                    continue
                raw = payload
                if raw[2] != sequence:
                    # The mailbox still holds the previous ACK on most first
                    # polls. Count it; a log record per report costs more than
                    # the poll and floods the session log.
                    totals['stale_acks'] += 1
                    stale_polls += 1
                    if feature_control and stale_polls > FEATURE_IMMEDIATE_REPOLLS:
                        now = time.perf_counter()
                        # One extra GET only for a still-unchanged MOVE mailbox
                        # within the first millisecond. Never repeat SET.
                        if (command == COMMAND_MOVE and raw == cached and
                                polls == FEATURE_IMMEDIATE_REPOLLS + 1 and
                                now - stage_started < FEATURE_FAST_POLL_WINDOW_S):
                            totals['fast_repolls'] += 1
                            continue
                        totals['stale_waits'] += 1
                        self._feature_poll_wait(deadline)
                        totals['stale_wait_s'] += time.perf_counter() - now
                    continue
                if raw[4] != (command & 0xFF):
                    raise HidTransportError(
                        "Arduino HID ACK command mismatch: "
                        f"expected=0x{command:02X} received=0x{raw[4]:02X}"
                    )
                stage_now = time.perf_counter()
                totals['ack_s'] += stage_now - stage_started
                bucket = ('ack_first', 'ack_second', 'ack_third', 'ack_fourth_or_later')[min(polls, 4) - 1]
                totals[bucket] += 1
                self.last_exchange_diagnostic.update(ack_polls=polls, status=raw[3])
                if self.capabilities & CAP_EXECUTION_US:
                    execution_us, = struct.unpack_from("<I", raw, 8)
                    self.last_exchange_diagnostic['firmware_us'] = execution_us
                    totals['firmware_samples'] += 1
                    totals['firmware_us'] += execution_us
                if raw[3] == STATUS_USB_WRITE_FAILED:
                    totals['usb_write_failures'] += 1
                    raise HidTransportError(
                        f"Arduino HID USB write failed for command 0x{command:02X}; delivery uncertain")
                if raw[3] != STATUS_OK:
                    raise HidTransportError(
                        f"Arduino HID command 0x{command:02X} failed with status {raw[3]}"
                    )
                self._mailbox, self._mailbox_at = bytes(raw), stage_now
                return raw


__all__ = [
    "COMMAND_ENTER_BOOTLOADER",
    "COMMAND_HEARTBEAT",
    "COMMAND_HELLO",
    "COMMAND_RELEASE_ALL",
    "HidCommandTransport",
    "HidDeviceSelector",
    "HidTransportError",
    "enumerate_hid_control_devices",
]
