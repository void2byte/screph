"""One-PC diagnostics for capture -> application -> standalone CV and text.

Run from the checkout with 'python -m tests.runtime_recognition_probe --text'.
The source generates numbered images. Only the server process uses the selected OCR runtime.
No device, live server, account key, project from disk or game is needed.
"""

import argparse
from contextlib import contextmanager, closing
from hashlib import sha256
import importlib.metadata
import json
import multiprocessing
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Thread

import numpy as np

from runtime.transport import zenoh_link as link
from runtime.host_capture.channels import ZenohChannel
from runtime.host_capture.publisher import FramePublisher
from runtime.host_capture.session import HostCaptureSession
from runtime.inspection import FrameReference
from runtime.program.frames import FrameInvalidated, FrameView
from runtime.program.recognition import service_client
from runtime.sources import CoordinateSpace, SourceFrame, SourceSpec
from screph_client.contracts import DEFAULT_FRAME_MODE, FRAME_MODES, valid_frame_id
from screph_client.framing import Parts, unpack

HOST = link.LOOPBACK
BACKEND = "rapidocr_ppocrv6_small"
MODULE = "tests.runtime_recognition_probe"


def shared(data):
    # Diagnostic only. Neither the application nor the adapter chooses a route from this result.
    return (isinstance(data, memoryview) and isinstance(data.obj, link._lib().ZBytes)
            and data.obj.as_shm() is not None)


def window_pixels(image):
    """Copy the union of both WGC crops, the frame counter and a distant textured patch."""
    return image[20:80, 30:110].tobytes(), image[100:108, 60:80].tobytes(), image[-8:, -32:].tobytes()


def _version():
    return importlib.metadata.version("eclipse-zenoh"), str(Path(link._lib().__file__).resolve())


class Camera:
    def __init__(self, width, height):
        import cv2
        from tests.test_recognition_lan import _frame

        self.image = _frame(size=(height, width))
        cv2.putText(self.image, "RUNTIME 42", (50, 180), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 3)
        self.spec = SourceSpec("camera", "image_series", "probe", "v1",
                                      CoordinateSpace("pixels", "v2", width, height))
        self.frames = 0
        self.cleanup_complete = False

    def read_next(self, timeout=None):
        self.frames += 1
        self.image[-1, -1, 0] = self.frames
        ref = FrameReference("session", "camera", str(self.frames), self.frames, "v2", self.frames * 100)
        h, w = self.image.shape[:2]
        return SourceFrame(ref, w, h, w * 3, "bgr8", self.image.tobytes())

    def close(self, reason):
        self.cleanup_complete = True

    request_stop = close


def _camera(width, height, version):
    from runtime.host_capture.zenoh_owner import serve

    assert _version()[0] == version
    serve(FramePublisher(Camera(width, height), node="workcell", slot="left", session_id="session",
                         encoding="raw", clock="recording", timestamp_origin="sequence"))


def _serve(channel, key, root, project, text, frame_mode, diagnostic_sha256):
    from automation_runtime.recognition_service import ProjectRecognition
    from automation_runtime.recognition_zenoh import recognition_listener
    from vision.ocr_lan_server import LanOCRServer, LocalEngine
    from tests.test_recognition_lan import _TextEngine

    samples = []

    class Measured(ProjectRecognition):
        def _request(self, body, **kwargs):
            head, arrays, timeout = super()._request(body, **kwargs)
            if "jobs" in head or "backend" in head:
                raw = unpack(body)[1]
                row = dict(route="cv" if "jobs" in head else "text", size=len(raw), shared=shared(raw))
                if "jobs" in head:
                    assert head["frame_mode"] == frame_mode
                    if frame_mode == "fast":
                        assert "frame_sha256" not in head
                    if not arrays:
                        row["reference"] = head["frame_id" if frame_mode == "fast" else "frame_sha256"]
                if arrays:
                    assert len(arrays) == 1 and not arrays[0].flags.writeable
                    assert np.shares_memory(arrays[0], np.frombuffer(raw, np.uint8))
                    assert isinstance(body, Parts) and body.contains_exactly(arrays[0])
                    if frame_mode == "fast":
                        assert body._local_sha256 is None
                        if diagnostic_sha256:  # Untimed synthetic probe only.
                            row["digest"] = sha256(arrays[0]).hexdigest()
                        else:
                            row["pixels"] = window_pixels(arrays[0])
                    else:
                        # Read the existing digest directly to avoid triggering a hash.
                        assert body._local_sha256 is not None
                        row["digest"] = body._local_sha256
                        if diagnostic_sha256:
                            assert sha256(arrays[0]).hexdigest() == row["digest"]
                samples.append(row)
            return head, arrays, timeout

    if text:
        from screen_selector.cv.methods.text_ocr import settings_access
        engine = LocalEngine(settings_access.neural_ocr_command_for_panel(None),
                             settings_access.neural_ocr_execution_for_panel(None))
        engine.prepare(BACKEND)
    else:
        engine = _TextEngine()

    def recognize(image, *, backend, timeout_sec=30.0, **kwargs):
        return engine.recognize(image, backend, timeout_sec)[0]

    projects = Measured({"demo": project}, root / "snapshots", text_backends=engine.backends,
                        text_recognizer=recognize if text else None)
    port = link.free_port(HOST)
    try:
        with LanOCRServer(HOST, port, HOST, key, engine, routes=projects.routes(), status_extra=projects.status,
                          runtime_open=recognition_listener(HOST, port)) as service:
            worker = Thread(target=service.serve_forever)
            worker.start()
            try:
                channel.send((port, _version()))
                channel.recv()
                channel.send(samples)
            finally:
                service.shutdown()
                worker.join()
    finally:
        projects.close()
        if text:
            engine.close()
        channel.close()


@contextmanager
def _service(root, text, samples, *, frame_mode="verified", diagnostic_sha256=True, frame_size_px=None):
    """The untimed synthetic probe and pool comparison independently hash received pixels."""
    from tests.test_recognition_lan import _project

    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    key = secrets.token_bytes(48)
    process = ctx.Process(target=_serve, args=(child, key, root, _project(root), text,
                                              frame_mode, diagnostic_sha256))
    process.start()
    child.close()
    try:
        assert parent.poll(300)
        port, version = parent.recv()
        assert _version() == version
        try:
            with closing(service_client(HOST, port, key, frame_mode=frame_mode,
                                        frame_size_px=frame_size_px)) as client:
                assert client.status()["recognition"]["lifecycle"] == "standalone"
                yield client
        finally:
            # Finish the child protocol even if capture or recognition failed.
            # Otherwise EOF in the reporter masks the original exception.
            parent.send("report")
            assert parent.poll(10)
            samples.extend(parent.recv())
    finally:
        parent.close()
        process.join(20)
        if process.is_alive():
            process.terminate()
            process.join()
        assert process.exitcode == 0


def check_after_stop(view, digest):
    """Still valid data must be exact. An owner that revoked its lease must refuse access."""
    try:
        pixels = view.image
    except FrameInvalidated:
        assert not view.packet.pixels_valid and shared(view.packet.pixels)
        return "revoked"
    assert sha256(pixels).hexdigest() == digest
    return "retained"


def check_crop_pair(frame_mode, image, checks, revision, digest):
    """Check pixel hashes or the common service frame and the two exact crop identities."""
    assert len(checks) == 2
    identities = set()
    for box, row in checks:
        assert row["project_sha256"] == revision
        if frame_mode == "verified":
            x, y, right, bottom = box
            expected = sha256(np.ascontiguousarray(image[y:bottom, x:right])).hexdigest()
            assert row["frame_sha256"] == expected and "frame_id" not in row
        else:
            assert "frame_sha256" not in row
            identity, separator, crop = row["frame_id"].partition("/")
            assert valid_frame_id(identity) and separator and crop == ",".join(map(str, box))
            identities.add(identity)
    if frame_mode == "verified":
        return digest
    assert len(identities) == 1
    return identities.pop()


def measure(root, width, height, count, text, *, frame_mode="verified"):
    from tests.test_recognition_lan import SUBJECT, _boxes

    samples, received, digests, forwarded, lines = [], [], [], [], []
    references = []
    with _service(root, text, samples, frame_mode=frame_mode) as client:
        rev = client.project("demo", prepare=[SUBJECT]).sha256
        command = [sys.executable, "-B", "-u", "-m", MODULE, "--camera", str(width), str(height), _version()[0]]
        channel = ZenohChannel(command)
        send = client._channel.peer.exchange

        def observe(request, *args, **kwargs):
            if isinstance(request, Parts) and unpack(request)[0]["meta"] is not None:
                forwarded.append(link._fields(request)["payload"] is view.packet.pixels.obj)
            return send(request, *args, **kwargs)

        client._channel.peer.exchange = observe
        with HostCaptureSession(channel, node="workcell", slot="left", kind="image_series", encoding="raw") as stream:
            for index in range(1, count + 1):
                view = FrameView(stream.read_next(timeout=10))
                received.append(shared(view.packet.pixels))
                assert view.image[-1, -1, 0] == index and not view.image.flags.writeable
                digest = sha256(view.image).hexdigest()
                digests.append(digest)
                if index == 1:
                    first = view
                checks = []
                for box in ([40, 20, 100, 80], [30, 20, 110, 82]):
                    row, = client.evaluate("demo", rev, view.image, [{"subject_id": SUBJECT, "crop": box}])
                    checks.append((box, row))
                    assert _boxes(row) == [(60 - box[0], 40 - box[1], 76 - box[0], 52 - box[1])], _boxes(row)
                references.append(check_crop_pair(frame_mode, view.image, checks, rev, digest))
                if text and index in (1, count):
                    result = client.read_text(view.image, backend=BACKEND, scale=1, timeout_sec=60)
                    words = result.get("ocr_line_data") or result["ocr_data"]
                    line = "".join(str(word["text"]) for word in words).upper().replace(" ", "")
                    assert "RUNTIME42" in line, line
                    lines.append(digest)
            assert sha256(first.image).hexdigest() == digests[0]
            first.check_pixels()
            stream.request_stop("owner")
        check_after_stop(first, digests[0])
    lifetime = check_after_stop(first, digests[0])
    requests = [row for row in samples if row["route"] == "cv"]
    cv = requests[::2]
    assert len(requests) == 2 * count and all(row["size"] == width * height * 3 for row in cv)
    assert all(row["size"] == 0 for row in requests[1::2])
    held = [row["reference"] for row in requests[1::2]]
    ocr = [row for row in samples if row["route"] == "text"]
    assert [row["digest"] for row in cv] == digests and held == references and len(set(held)) == count
    assert [row["digest"] for row in ocr] == lines
    assert len(forwarded) == len(cv) + len(ocr) and all(forwarded), (forwarded, len(cv), len(ocr))
    return dict(width=width, height=height, frames=count, bytes=width * height * 3,
                capture_shm=received, cv_shm=[row["shared"] for row in cv],
                text_shm=[row["shared"] for row in ocr], forwarded_original=sum(forwarded),
                references=len(held), first_after_stop=lifetime, frame_mode=frame_mode, diagnostic_sha256=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera", nargs=3)
    parser.add_argument("--text", action="store_true")
    parser.add_argument("--frame-mode", choices=FRAME_MODES, default=DEFAULT_FRAME_MODE)
    parser.add_argument("--count", type=int, default=12)
    args = parser.parse_args()
    if args.camera:
        return _camera(int(args.camera[0]), int(args.camera[1]), args.camera[2])
    if not 2 <= args.count <= 255:
        parser.error("Use 2..255 distinct frames")
    print("Zenoh", *_version(), flush=True)
    for width, height in ((560, 300), (1920, 1032)):
        with tempfile.TemporaryDirectory() as root:
            result = measure(Path(root), width, height, args.count, args.text, frame_mode=args.frame_mode)
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
