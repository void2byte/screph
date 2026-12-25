"""Internal Linux process supervisor; RPC data stays on inherited stdin/stdout.

A private socket carries activation and a cgroup.kill descriptor. The target
cannot start before that capability arrives, and never inherits control FDs.
"""
from __future__ import annotations

import array
import errno
import os
from pathlib import Path
import selectors
import socket
import struct
import subprocess
import sys
import time


# Network byte order with explicit field sizes; never native struct padding.
# Activation: tag[4], nonce[16]. Start: additionally PID uint32/start_ticks
# uint64. Exit: additionally indication uint8/status uint32.
ACTIVATE = b"ACT2"
ACTIVATED = b"ACK2"
TARGET_EXIT = b"EXT2"
ACTIVATION_PACKET = struct.Struct("!4s16s")
IDENTITY_PACKET = struct.Struct("!4s16sIQ")
EXIT_PACKET = struct.Struct("!4s16sIQBI")
MAX_CONTROL_PACKET_BYTES = 64
MAX_TARGET_PID = (1 << 31) - 1
MAX_TARGET_TICKS = (1 << 63) - 1
MAX_TARGET_SIGNAL = 64
SEND_TIMEOUT = 1.0
MAX_SEND_ATTEMPTS = 64
FAILED = b"failed-v1"


def _receive_activation(control, owner_fd, *, timeout=10.0):
    descriptors = []
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(control, selectors.EVENT_READ)
            selector.register(owner_fd, selectors.EVENT_READ)
            ready = selector.select(timeout)
            # Parent death wins even if an activation packet is also queued.
            if not ready or any(key.fileobj == owner_fd for key, _ in ready):
                raise ValueError("owner_unavailable")
        packet, ancillary, flags, _ = control.recvmsg(
            MAX_CONTROL_PACKET_BYTES + 1, socket.CMSG_SPACE(4 * array.array("i").itemsize),
            socket.MSG_CMSG_CLOEXEC)
        unexpected = False
        for level, kind, data in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                integers = array.array("i")
                integers.frombytes(data[:len(data) - len(data) % integers.itemsize])
                descriptors.extend(integers)
            else:
                unexpected = True
        if (len(packet) != ACTIVATION_PACKET.size or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
                or unexpected or len(descriptors) != 1):
            raise ValueError("invalid_activation")
        kind, nonce = ACTIVATION_PACKET.unpack(packet)
        if kind != ACTIVATE or nonce == b"\0" * 16:
            raise ValueError("invalid_activation")
        result = descriptors[0]
        os.set_inheritable(result, False)
        descriptors.pop()
        return result, nonce
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


def _terminate_group(kill_fd, control):
    """Retain the supervisor if the kernel cannot complete the kill request."""
    while True:
        try:
            if os.write(kill_fd, b"1") != 1:
                raise OSError("short_cgroup_kill")
            return  # SIGKILL also targets this supervisor.
        except OSError:
            try:
                control.send(FAILED, socket.MSG_DONTWAIT)
            except OSError:
                pass
            # Do not abandon a potentially running target on a failed kill.
            # The parent reports incomplete cleanup while this owner remains.
            time.sleep(.25)


def _stop_ready(ready, control, owner_fd):
    return any(key.fileobj == owner_fd
               or key.fileobj == control and mask & selectors.EVENT_READ for key, mask in ready)


def _send_packet(control, owner_fd, packet, *, deadline):
    """Only complete seqpackets; stop/death outrank a backpressured receipt."""
    if not packet or len(packet) > MAX_CONTROL_PACKET_BYTES:
        raise ValueError("invalid_status_packet")
    with selectors.DefaultSelector() as guard:
        guard.register(owner_fd, selectors.EVENT_READ)
        guard.register(control, selectors.EVENT_READ)
        for _ in range(MAX_SEND_ATTEMPTS):
            if time.monotonic() >= deadline:
                raise TimeoutError("target_status_send_timeout")
            if _stop_ready(guard.select(0), control, owner_fd):
                raise ValueError("owner_unavailable")
            try:
                sent = control.send(packet, socket.MSG_DONTWAIT)
            except InterruptedError:
                continue
            except OSError as error:
                if error.errno not in {errno.EAGAIN, errno.EWOULDBLOCK}:
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("target_status_send_timeout") from None
                with selectors.DefaultSelector() as writable:
                    writable.register(owner_fd, selectors.EVENT_READ)
                    writable.register(control, selectors.EVENT_READ | selectors.EVENT_WRITE)
                    ready = writable.select(remaining)
                if not ready:
                    raise TimeoutError("target_status_send_timeout") from None
                if _stop_ready(ready, control, owner_fd):
                    raise ValueError("owner_unavailable") from None
                continue
            if sent != len(packet):
                # A short seqpacket is a protocol failure; never send a suffix.
                raise ValueError("target_status_short_send")
            return
    raise TimeoutError("target_status_send_budget")


def _read_target_start_ticks(pid):
    if type(pid) is not int or not 0 < pid <= MAX_TARGET_PID:
        raise ValueError("target_identity_unconfirmed")
    with Path(f"/proc/{pid}/stat").open("rb") as stream:
        raw = stream.read(4097)
    try:
        if len(raw) > 4096:
            raise ValueError
        prefix, tail = raw.rsplit(b")", 1)
        original_pid, _comm = prefix.split(b"(", 1)
        fields = tail.split()
        if int(original_pid) != pid or not fields[19].isdigit():
            raise ValueError
        ticks = int(fields[19])
        if not 0 < ticks <= MAX_TARGET_TICKS:
            raise ValueError
        return ticks
    except (ValueError, IndexError):
        raise ValueError("target_identity_unconfirmed") from None


def _target_exit_packet(target_fd, target, ticks, nonce):
    pid = target.pid
    # This guardian still owns the unreaped child while its start ticks are
    # checked. Then one pidfd wait consumes exactly that child's status;
    # ECHILD/empty WNOHANG are never receipts or numeric-PID reap authority.
    try:
        if _read_target_start_ticks(pid) != ticks:
            raise ValueError
    except (OSError, ValueError):
        raise ValueError("target_exit_unconfirmed") from None
    try:
        status = os.waitid(os.P_PIDFD, target_fd, os.WEXITED | os.WNOHANG)
    except OSError:
        raise ValueError("target_exit_unconfirmed") from None
    if (status is None or type(status.si_pid) is not int or status.si_pid != pid
            or type(status.si_code) is not int or type(status.si_status) is not int):
        raise ValueError("target_exit_unconfirmed")
    if status.si_code == os.CLD_EXITED and 0 <= status.si_status <= 255:
        indication = 0
    elif status.si_code in {os.CLD_KILLED, os.CLD_DUMPED} and 0 < status.si_status <= MAX_TARGET_SIGNAL:
        indication = 2 if status.si_code == os.CLD_DUMPED else 1
    else:
        raise ValueError("target_exit_unconfirmed")
    # waitid already reaped this direct child. Keep Popen's bookkeeping exact
    # so its destructor cannot perform a second wait against a recycled PID,
    # even if terminal send is interrupted by stop/death/backpressure.
    target.returncode = status.si_status if indication == 0 else -status.si_status
    return EXIT_PACKET.pack(TARGET_EXIT, nonce, pid, ticks, indication, status.si_status)


def supervise(owner_fd, control, command):
    kill_fd, nonce = _receive_activation(control, owner_fd)
    target_fd = None
    try:
        target = subprocess.Popen(command, close_fds=True)
        target_fd = os.pidfd_open(target.pid, 0)
        ticks = _read_target_start_ticks(target.pid)
        _send_packet(control, owner_fd, IDENTITY_PACKET.pack(ACTIVATED, nonce, target.pid, ticks),
                     deadline=time.monotonic() + SEND_TIMEOUT)
        with selectors.DefaultSelector() as selector:
            selector.register(owner_fd, selectors.EVENT_READ)
            selector.register(target_fd, selectors.EVENT_READ)
            selector.register(control, selectors.EVENT_READ)
            ready = selector.select()
        # Observed parent death or post-activation stop traffic/EOF wins even
        # if target exit is ready in the same set. Such a stop has no receipt.
        if not _stop_ready(ready, control, owner_fd):
            if not any(key.fileobj == target_fd for key, _ in ready):
                raise ValueError("target_exit_unconfirmed")
            packet = _target_exit_packet(target_fd, target, ticks, nonce)
            _send_packet(control, owner_fd, packet, deadline=time.monotonic() + SEND_TIMEOUT)
        # Target exit, parent exit, or control EOF/protocol traffic all end the
        # same owned cgroup, including descendants in other sessions/namespaces.
        _terminate_group(kill_fd, control)
    except BaseException:
        _terminate_group(kill_fd, control)
        raise
    finally:
        if target_fd is not None:
            os.close(target_fd)
        os.close(kill_fd)


def main(arguments=None):
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    if (sys.platform != "linux" or len(arguments) < 4 or arguments[2] != "--"
            or not Path(arguments[3]).is_absolute()):
        return 125
    owner_fd = control_fd = None
    control = None
    try:
        proposed_owner, proposed_control = int(arguments[0]), int(arguments[1])
        if proposed_owner < 3 or proposed_control < 3 or proposed_owner == proposed_control:
            return 125
        owner_fd, control_fd = proposed_owner, proposed_control
        os.set_inheritable(owner_fd, False)
        os.set_inheritable(control_fd, False)
        control = socket.socket(fileno=control_fd)
        supervise(owner_fd, control, arguments[3:])
        return 0
    except (OSError, ValueError):
        return 125
    finally:
        if control is not None:
            control.close()
        if owner_fd is not None and owner_fd >= 3:
            try:
                os.close(owner_fd)
            except OSError:
                pass  # This exiting helper has not transferred that descriptor.


if __name__ == "__main__":
    raise SystemExit(main())
