"""One local, non-commanding observer per assigned FakerInput worker."""

from __future__ import annotations

from multiprocessing import get_context, parent_process
from multiprocessing.connection import wait
import secrets
from threading import Event, Thread
from time import monotonic, perf_counter_ns, sleep

from .ledger import journal_directory
from .liveness import ControlLoss
from .protocol import DESKTOP_RESOURCE, Refused, hex_string, number, require
from .release_witness import after_exit, binding


# The observer stamps our report when its window receives it, after the OS input tick.
OWN_REPORT_DELAY_MS = 250
OWN_REPORT_WAIT_NS = 150_000_000


def _neutral(pointer, send):
    from screph_input.input_devices import desktop

    if send:
        pointer.release()
    end = perf_counter_ns() + 500_000_000
    while desktop.focus_controls_held():
        require(perf_counter_ns() < end, "execution.release_unknown")
        sleep(.005)
    return perf_counter_ns()


def _observe(pipe, grant, ticket):
    """The spawn sentinel is a retained handle. EOF, timeout and PID lookup never prove exit."""
    import win32gui
    from screph_input.windows_native.assigned_pointer import AssignedPointer

    parent = parent_process()
    require(parent is not None and parent.is_alive() and grant.resource == DESKTOP_RESOURCE)
    pointer = AssignedPointer()
    closed = False
    try:
        identity = pointer.open()
        pipe.send_bytes(identity.encode("ascii"))
        notified = False
        next_check = 0
        own_sent = None
        while True:
            ready = wait((parent.sentinel, pipe), .005)
            if parent.sentinel in ready:
                break
            if pipe in ready:
                try:
                    if pipe.recv_bytes(8) == b"close":
                        return
                except (EOFError, OSError):
                    # An interrupted teardown is not a request to release. Wait for the process.
                    wait((parent.sentinel,))
                    break
            try:
                if win32gui.PumpWaitingMessages():
                    raise RuntimeError("observer closed")
                now = perf_counter_ns()
                if not notified and now >= next_check:
                    pointer.verify()
                    next_check = now + 250_000_000
                    pipe.send_bytes(b"pulse")
                if not notified and pointer.activity_ns:
                    pipe.send_bytes(str(pointer.activity_ns).encode("ascii"))
                    pointer.activity_ns = None
                if not notified and pointer.own_tick is not None and pointer.own_tick != own_sent:
                    own_sent = pointer.own_tick
                    pipe.send_bytes(b"own%d" % own_sent)
            except Exception:
                if not notified:
                    notified = True
                    try:
                        pipe.send_bytes(b"failed")
                    except OSError:
                        pass
        signal_ns = perf_counter_ns()
        require(not parent.is_alive(), "execution.owner_not_exited")

        def neutralize(send):
            nonlocal closed
            observed = _neutral(pointer, send)
            closed = True
            pointer.close()
            return observed

        after_exit(journal_directory(), grant, ticket, signal_ns, neutralize)
    finally:
        if not closed:
            pointer.close()
        pipe.close()


def _ready_collection(pipe, deadline):
    """Wait only before admission. A late reply cannot arm an observer for this grant."""
    remaining = deadline - monotonic()
    require(remaining > 0 and pipe.poll(remaining), "execution.release_guard_deadline")
    collection = pipe.recv_bytes(64).decode("ascii")
    require(monotonic() < deadline, "execution.release_guard_deadline")
    require(hex_string(collection), "execution.release_guard_unavailable")
    return collection


class ReleaseObserver:
    """The command and STOP threads read only the local loss latch."""

    def __init__(self, grant, scope, *, opening_deadline):
        from screph_input.windows_native.faker_input_transport import pin_worker_collection

        # A cold watcher is another Windows spawn. Share the opening budget,
        # reserving its bounded join time before the outer deadline. No heartbeat
        # or input is authorized until the collection is actually pinned.
        deadline = monotonic() + 10 if opening_deadline is None else opening_deadline - 5
        require(monotonic() < deadline, "execution.release_guard_deadline")
        ctx = get_context("spawn")
        self._pipe, peer = ctx.Pipe()
        ticket = secrets.token_hex(32)
        self.binding = binding(grant.identity, ticket)
        self._scope = scope
        self._closing = Event()
        self._loss = None
        self._own_tick = None
        self._reader = None
        self._process = ctx.Process(target=_observe, args=(peer, grant, ticket),
                                    name="screph-assigned-pointer", daemon=True)
        try:
            self._process.start()
        finally:
            peer.close()
        try:
            collection = _ready_collection(self._pipe, deadline)
            pin_worker_collection(collection)
            self._last = perf_counter_ns()
            self._reader = Thread(target=self._read, name="input-release-watch", daemon=True)
            self._reader.start()
        except BaseException as error:
            self.close()
            if isinstance(error, Refused):
                raise
            raise Refused("execution.release_guard_unavailable") from error

    def _read(self):
        try:
            while not self._closing.is_set():
                message = self._pipe.recv_bytes(32)
                now = perf_counter_ns()
                if message == b"pulse":
                    self._last = now
                elif message.isdigit() and number(int(message), 1, now):
                    self._loss = ControlLoss(self._scope + ".operator_active", int(message))
                    self._last = now
                elif message.startswith(b"own") and message[3:].isdigit() and int(message[3:]) <= 0xFFFFFFFF:
                    self._own_tick = int(message[3:])
                else:
                    break
        except (EOFError, OSError):
            pass
        if not self._closing.is_set():
            self._loss = ControlLoss("execution.control_unavailable", perf_counter_ns())

    def loss(self):
        loss, last = self._loss, self._last
        if ((loss is None or loss.code.endswith(".operator_active"))
                and perf_counter_ns() - last > 2_000_000_000):
            # A delayed pulse inhibits dispatch. The reader can still report
            # another pulse or a real EOF. Never overwrite either result.
            return ControlLoss(self._scope + ".control_pending", last + 2_000_000_000)
        return loss

    def explains(self, tick, *, wait_ns=OWN_REPORT_WAIT_NS):
        """True when the last OS input tick is a report of our own FakerInput pointer.

        GetLastInputInfo also moves for the zero report of our own release or close. The
        observer has seen no foreign pointer activity, and the last input tick is not later
        than our own report: a later key or foreign mouse moves it past that report. Wait
        briefly for the observer's message, which follows the OS tick.
        """
        deadline = perf_counter_ns() + wait_ns
        while True:
            own = self._own_tick
            if self.loss() is not None:
                return False
            if own is not None and (own - tick) & 0xFFFFFFFF <= OWN_REPORT_DELAY_MS:
                return True
            if perf_counter_ns() >= deadline:
                return False
            sleep(.005)

    def close(self):
        self._closing.set()
        try:
            if self._process.is_alive():
                try:
                    self._pipe.send_bytes(b"close")
                except OSError:
                    pass
            self._process.join(5)
            if self._reader:
                self._reader.join(1)
            require(self._process.exitcode == 0 and not (self._reader and self._reader.is_alive()),
                    "execution.release_guard_cleanup")
            self._process.close()
        finally:
            self._pipe.close()
