"""An assigned synthetic source, separate control and a device that only changes bytes in memory."""
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from queue import Queue
import sys
from threading import Event

import pytest

from runtime.transport import zenoh_link as z
from runtime.host_capture.protocol import CaptureError
from runtime.host_capture.publisher import FramePublisher
from runtime.host_capture.session import HostCaptureSession
from runtime.host_execution.drag import DRAG
from runtime.host_execution.owner import ExecutionNode
from runtime.host_execution.session import ExecutionSession
from runtime.host_execution.testing import DropReceipt, PeerLane, RecordingDrag, offer
from runtime.inspection import FrameReference
from runtime.program.commands import Decision
from runtime.program.session import Observation, ProgramSession
from runtime.sources import CoordinateSpace, SourceFrame, SourceSpec


@pytest.mark.skipif(sys.platform != "win32", reason="LocalWindow launches the Windows kit")
def test_only_the_local_frame_relay_prepares_a_uhd_pool(tmp_path, monkeypatch):
    from runtime.host_execution import window_route
    from runtime.host_execution.protocol import Refused
    from runtime.host_execution.window_access import KIT
    from runtime.host_execution.window_resource import WindowResource

    # Run the three real relay processes. Record their Zenoh settings and stop before opening a worker.
    (tmp_path / "window-node.json").write_text(json.dumps({"schema": KIT}))
    module = tmp_path / "runtime/host_execution/window_console.py"
    module.parent.mkdir(parents=True)
    module.touch()
    monkeypatch.setattr(window_route, "_ENDPOINT", "probe")
    (tmp_path / "probe.py").write_text(f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
from runtime.host_execution import bridge, window_console
from runtime.host_execution.protocol import Refused
from runtime.transport import zenoh_link

zenoh = zenoh_link._lib()
original = zenoh.open

def observe(config):
    Path(sys.argv[2] + ".json").write_text(config.get_json("transport/shared_memory"))
    return original(config)

def refuse_worker(*args, **kwargs):
    raise Refused("test.before_worker")

zenoh.open = observe
bridge.capture.relay = refuse_worker
bridge.main("window", window_console._assignment, None)
""", encoding="utf-8")
    route = window_route.LocalWindow("station", tmp_path, Path(sys.executable), "warp", None)
    resource = WindowResource("station", "left", "a" * 64, 3840, 2160, (), "b" * 64)
    with pytest.raises(Refused, match="test.before_worker"):
        window_route.open_window(route, "a" * 32, resource.select("observe"))
    default = json.loads(z._lib().Config().get_json("transport/shared_memory"))
    for lane in ("commands", "control"):
        assert json.loads((tmp_path / f"{lane}.json").read_bytes()) == default
    frames = json.loads((tmp_path / "frames.json").read_bytes())
    assert frames["mode"] == "init" and frames["transport_optimization"]["pool_size"] == 256 * 1024**2


class FakePanel:
    def __init__(self, device):
        self.device = device
        self.spec = SourceSpec("camera", "image_series", "tape", "clip-1",
                                      CoordinateSpace("pixels", "v2", 1920, 1032))
        self.frames = 0
        self.cleanup_complete = False
        self.started, self.resume = Event(), Event()

    def read_next(self, timeout=None):
        self.frames += 1
        if self.frames == 3:
            self.started.set()
            assert self.resume.wait(12)
        ref = FrameReference("session", "camera", str(self.frames), self.frames, "v2", self.frames * 100)
        return SourceFrame(ref, 1920, 1032, 5760, "bgr8", bytes([len(self.device.calls)]) * (1920 * 1032 * 3))

    def close(self, reason):
        self.cleanup_complete = True

    request_stop = close


def make_owner(directory):
    device = RecordingDrag()
    source = FakePanel(device)
    pub = FramePublisher(source, node="mock", slot="left", session_id="session", encoding="raw",
                         clock="recording", timestamp_origin="sequence")
    owner = ExecutionNode(directory, resource=device.resource, open_pair=lambda _: (pub, device),
                          run="run", release="project.1",
                          clock_ns=lambda: source.frames * 100 + 5, heartbeat_ns=25_000_000_000)
    return owner, source


def program(offers, observe, *, stop_pair):
    frames, commands, control = map(PeerLane, offers)
    images = HostCaptureSession(frames, node="mock", slot="left", kind="image_series")
    retained = []

    def recognize(frame):
        if not retained:
            retained.append(frame)
        return Observation(frame.frame_ref, dict(pixel=frame.pixels[0]))

    with ExecutionSession(images, DropReceipt(commands), control, run_id="run", release="project.1") as session:
        task = ProgramSession(run_id="run", session_id="session", source=session, executor=session.executor,
                              recognize=recognize)

        def decide(before):
            assert before.values["pixel"] == 0
            return Decision("move", DRAG, dict(start=(0, 0, 1, 1), end=(1, 1, 1, 1)))

        lost = task.step(decide, timeout=5, confirm=lambda after: after.values["pixel"] == 1)
        assert lost.status == "unknown"
        try:
            task.step(decide, timeout=2, confirm=bool)
        except RuntimeError as err:
            assert "reconcile_required" in str(err)
        else:
            raise AssertionError("Command could be repeated")
        result = task.reconcile()
        assert result.status == "completed" and result.command_id == lost.command_id
        checked = task.verify(timeout=5)
        assert checked.status == "confirmed" and checked.command_id == lost.command_id
        assert checked.frame.captured_at_ns > result.evidence.boundary_ns
        with ThreadPoolExecutor(1) as pool:
            busy = pool.submit(session.read_next, 15)
            observe(session, busy)
            if stop_pair:
                assert busy.result(timeout=5) is None
            else:
                # Only the executor was stopped. The reader must receive the node's
                # explicit refusal, never pixels sampled across the STOP boundary.
                with pytest.raises(CaptureError) as error:
                    busy.result(timeout=5)
                assert error.value.code == "capture.stopped"
    assert session.cleanup_complete and session.executor.revoked
    report = session.executor.stop_report
    assert report.reason == "execution.stopped" and report.command_id == lost.command_id
    assert report.release == "confirmed" and report.release_observed_ns <= report.signal_ns
    assert report.cancellation == "returned" and report.revoked_ns <= report.cancel_started_ns
    # The first decision remains readable after a different frame, STOP and release of the Zenoh reader.
    saved, = retained
    assert saved.frame_ref.sequence == 1 and memoryview(saved.pixels).readonly
    assert saved.pixels == bytes(1920 * 1032 * 3)
    return dict(recovered=True, duplicate_blocked=True, confirmed=True,
                boundary=result.evidence.boundary_ns, verified=checked.frame.captured_at_ns)


@pytest.mark.parametrize("stop_pair", [False, True], ids=["executor", "session"])
def test_control_remains_live_during_frame_and_lost_receipt(tmp_path, stop_pair):
    with ExitStack() as stack:
        node, tape = make_owner(tmp_path)
        stack.callback(node.close)

        def capture(data):
            # Only the test can fill the queue behind the single-reader capture API.
            if data == b"queue-probe":
                return b"drained"
            return node.capture(data)

        lanes = [offer(stack, capture), offer(stack, lambda data: node.exchange("commands", data)),
                 offer(stack, lambda data: node.exchange("control", data))]
        answers = Queue()

        def interrupt(session, busy):
            try:
                assert tape.started.wait(4)
                peer = session.frames._channel.peer
                for _ in range(2):
                    peer.session.get(peer.key, payload=b"queue-probe", handler=answers.put, timeout=10)
                assert answers.get(timeout=3).err.payload.to_bytes() == b"busy"
                if stop_pair:
                    session.request_stop("operator")
                else:
                    session.executor.request_stop()
                assert node.device.cancelled.wait(3) and not busy.done()
                assert answers.empty()
            finally:
                tape.resume.set()

        program(lanes, interrupt, stop_pair=stop_pair)
        assert answers.get(timeout=3).ok.payload.to_bytes() == b"drained"
        assert len(node.device.calls) == 1 and tape.frames == 3


def test_link_change_during_binding_or_idle_is_terminal():
    from types import SimpleNamespace
    import zenoh

    class Info:
        def __init__(self):
            self.link = SimpleNamespace(zid="one", src="tls/127.0.0.1:3100", dst="tls/127.0.0.1:3200")
            self.events = [SimpleNamespace(kind=zenoh.SampleKind.PUT, link=self.link)]
            self.zids = ["one"]
            self.snapshots = 0

        def declare_link_events_listener(self, *, history):
            assert history
            return self

        def try_recv(self):
            return self.events.pop(0) if self.events else None

        def links(self):
            self.snapshots += 1
            return [self.link]

        def peers_zid(self):
            return self.zids

    for fault in ("during_bind", "idle", "same_id_reconnect", "extra", "wrong_address"):
        info = Info()
        guard = z._Peer(SimpleNamespace(info=info), z.LOOPBACK)
        if fault == "during_bind":
            info.events.append(SimpleNamespace(kind=zenoh.SampleKind.DELETE))
        elif fault == "wrong_address":
            info.link.dst = "tls/192.0.2.1:3200"
        else:
            guard.verify()
            guard.verify(idle=True)
            if fault == "same_id_reconnect":
                info.events.extend([SimpleNamespace(kind=kind) for kind in (zenoh.SampleKind.DELETE, zenoh.SampleKind.PUT)])
            else:
                info.zids = [] if fault == "idle" else ["one", "other"]
        with pytest.raises(z.LinkError):
            guard.verify(idle=True)
        info.zids, info.events = ["one"], []
        with pytest.raises(z.LinkError):
            guard.verify()
        assert info.snapshots == 1
