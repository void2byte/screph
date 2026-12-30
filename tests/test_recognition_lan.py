"""Markup recognition over the LAN server (ADR-044): the real listener, the real
project executor and a real saved Template-Match binding on the loopback address.

No game, no second PC and no text model: the text route runs against a stub
of the text method.
"""
from contextlib import closing, contextmanager
import hashlib
import io
import json
import socket
import threading
import uuid

import numpy as np
import pytest
from PIL import Image

from automation_runtime.recognition_service import EXPLICIT_MODES, ProjectRecognition
from automation_runtime.recognition_zenoh import recognition_listener
from schemas.project_validation import validate_canonical_project_schema
from screph_client import framing
from screph_client.contracts import (RECOGNITION_SCHEMA, ProjectChanged, RecognitionConfigurationError,
                                     RecognitionError, RecognitionUnavailable)
from screph_client.recognition import RETRY_AFTER_S, RecognitionClient
from vision.ocr_lan_contracts import parse_projects
from vision.ocr_lan_server import LanOCRServer, RouteRefusal
from vision.ocr_neural import NeuralOCRExecution

KEY = b"k" * 48
BACKEND = "rapidocr_ppocrv6_small"
SUBJECT = "sign-1"


def _template():
    rng = np.random.default_rng(7)
    return rng.integers(0, 255, (12, 16, 3), dtype=np.uint8)


def _frame(at=(60, 40), size=(120, 200)):
    frame = np.full((*size, 3), 20, dtype=np.uint8)
    x, y = at
    frame[y:y + 12, x:x + 16] = _template()
    return frame


def _project(tmp_path, *, full_image=True, alpha=None, file="published/markup.json"):
    """A canonical project with one element bound to Template-Match on a stored template."""
    from project_core.paths import project_artifact_dir_name
    from project_core.storage import ArtifactStore
    from screen_selector.cv.reference_assets import PREFIX, artifact_ref

    buffer = io.BytesIO()
    rgb = _template()[:, :, ::-1]
    pixels = rgb if alpha is None else np.dstack((rgb, alpha))
    Image.fromarray(pixels).save(buffer, format="PNG")
    raw = buffer.getvalue()
    uri = PREFIX + hashlib.sha256(raw).hexdigest()
    path = tmp_path / file
    root = path.parent / project_artifact_dir_name(path)
    root.mkdir(parents=True)
    ArtifactStore(root).write_bytes(artifact_ref(uri), raw)
    binding = {
        "format": "screph.cv-compute-binding.v1", "mode": "Template-Match",
        "ui_mode": "single_method", "cv_mode": "general",
        "params": {"template_path": uri, "threshold": 0.95, "top_k": 5},
        "pipeline": {}, "graph": {}, "full_image": full_image,
        "source_ref": "source.png", "source_sha256": "a" * 64,
        "presentation_id": "", "presentation_recipe_hash": "",
    }
    if alpha is not None:
        binding["params"]["method"] = "ccorr_normed"
    element = {
        "id": SUBJECT, "uuid_val": "stable-sign-uuid", "name": "undock.button",
        "bounding_box": {"x1": 60, "y1": 40, "width": 16, "height": 12},
        "geometry": {"schema_version": "screph.geometry.v1", "type": "rect",
                     "space": "screenshot_raw_px", "units": "px", "origin": "top_left",
                     "bbox": {"x": 60, "y": 40, "w": 16, "h": 12},
                     "closed": True, "geometry_revision": 0,
                     "source": {"revision": "a" * 64, "size_px": {"w": 200, "h": 120}}},
        "image_series": [], "properties": {"cv_compute_binding": binding},
    }
    payload = {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project", "schema_version": "0.3.0",
        "project_info": {"project_id": str(uuid.uuid4()), "name": "Published markup",
                         "version": "3.0.0", "annotation_timestamp": "2026-12-02T00:00:00"},
        "artifact_root": root.name,
        "coordinate_contract": {"space": "screenshot_raw_px", "units": "px",
                                "origin": "top_left", "raw_size_px": {"w": 200, "h": 120},
                                "source_image_sha256": "a" * 64},
        "canvas_object_state": {"hidden_ids": {"element": [], "feature": [], "edge": []},
                                "locked_objects": []},
        "canvas_layer_state": {"layers": [
            {"id": key, "visible": True, "opacity": 1.0}
            for key in ("base", "cv", "annotations", "features", "agent", "measurements")
        ]},
        "gui_elements": [element], "image_features": [], "edges": [],
    }
    assert not validate_canonical_project_schema(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.with_name(f"{path.stem}.timeline-state.json").write_text(json.dumps({"sources": [
        {"asset_id": "frame-a", "asset_revision_id": "r1", "path": "x\\timeline-sources\\set100\\a.png"}]}),
        encoding="utf-8")
    return path


class _TextEngine:
    backends = (BACKEND,)
    execution = NeuralOCRExecution(6, "cpu")
    device = "cpu"


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return port if port >= 1024 else 47631


@pytest.fixture
def served(tmp_path, request):
    project = _project(tmp_path, alpha=getattr(request, "param", None))
    with _serving(project, tmp_path) as result:
        yield result


@pytest.fixture
def verified_client(served):
    with closing(RecognitionClient("127.0.0.1", served.port, KEY, frame_mode="verified")) as client:
        yield client


@pytest.fixture(params=["fast", "verified"])
def frame_client(served, verified_client, request):
    return served.client if request.param == "fast" else verified_client


@contextmanager
def _serving(project, tmp_path, *, pins=None, reader=None, reuse=None):
    recognition = ProjectRecognition(parse_projects(f"demo={project}"), tmp_path / "snapshots" if pins is None else None,
                                     pinned_projects=pins, text_recognizer=reader or (lambda image, **kwargs: {"lines": []}),
                                     text_backends=(BACKEND,), reuse=reuse)
    port = _free_port()
    server = LanOCRServer("127.0.0.1", port, "127.0.0.1", KEY, _TextEngine(),
                          routes=recognition.routes(), status_extra=recognition.status,
                          runtime_open=recognition_listener("127.0.0.1", port))
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    client = RecognitionClient("127.0.0.1", port, KEY)
    try:
        yield SimpleServed(project, recognition, server, client, port, tmp_path)
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(3)
        recognition.close()


class SimpleServed:
    def __init__(self, project, recognition, server, client, port, tmp_path):
        self.project, self.recognition, self.server = project, recognition, server
        self.client, self.port, self.tmp_path = client, port, tmp_path


def _boxes(row):
    return sorted(tuple(region["bbox_xyxy"]) for region in row["source_regions"]
                  if region["origin"] == "detection")


_TEMPLATE_ALPHA = np.pad(np.full((6, 7), 255, dtype=np.uint8), ((3, 3), (4, 5)))


@pytest.mark.parametrize("served", [_TEMPLATE_ALPHA], indirect=True, ids=["transparent"])
def test_saved_template_alpha_masks_the_background_locally_and_over_lan(served):
    from automation_runtime.project_cv import prepare_project_cv

    frame = np.full((120, 200, 3), 20, dtype=np.uint8)
    template = _template()
    region = frame[40:52, 60:76]
    region[_TEMPLATE_ALPHA != 0] = template[_TEMPLATE_ALPHA != 0]
    revision = served.client.project("demo", prepare=[SUBJECT]).sha256
    prepared = prepare_project_cv(served.project, (SUBJECT,))
    for image, expected in ((frame, [(60, 40, 76, 52)]), (np.full_like(frame, 20), [])):
        remote, = served.client.evaluate("demo", revision, image, [{"subject_id": SUBJECT}])
        local = prepared.evaluate(SUBJECT, image).to_dict()
        assert _boxes(local) == _boxes(remote) == expected


@pytest.mark.parametrize("parameter,alpha,expected_channels", [
    ("reference_path", _TEMPLATE_ALPHA, 3),
    ("template_path", np.full_like(_TEMPLATE_ALPHA, 255), 3),
    ("template_path", _TEMPLATE_ALPHA, 4),
])
def test_stored_reference_decodes_transparency_only_for_templates(parameter, alpha, expected_channels):
    from screen_selector.cv.reference_assets import PIXELS_KEY, PREFIX, with_reference_pixels

    buffer = io.BytesIO()
    Image.fromarray(np.dstack((_template()[:, :, ::-1], alpha))).save(buffer, format="PNG")
    raw = buffer.getvalue()
    uri = PREFIX + hashlib.sha256(raw).hexdigest()
    decoded = with_reference_pixels({parameter: uri}, [(uri, raw)])[PIXELS_KEY][uri]
    assert decoded.shape == (*alpha.shape, expected_channels)
    np.testing.assert_array_equal(decoded[:, :, :3], _template())
    if expected_channels == 4:
        np.testing.assert_array_equal(decoded[:, :, 3], alpha)
    assert not decoded.flags.writeable


def test_status_names_projects_without_paths(served):
    status = served.client.status()
    recognition = status["recognition"]
    assert [row["name"] for row in recognition["projects"]] == ["demo"]
    assert recognition["lifecycle"] == "standalone"
    assert recognition["projects"][0]["available"] is True
    assert set(recognition["encodings"]) >= {"raw"} and recognition["explicit_modes"] == sorted(EXPLICIT_MODES)
    assert str(served.tmp_path) not in json.dumps(status) and "published" not in json.dumps(status)


def test_immutable_release_no_snapshot_or_disk_cache(tmp_path, monkeypatch):
    from automation_runtime import project_cv

    source = _project(tmp_path)
    pins = {"demo": hashlib.sha256(source.read_bytes()).hexdigest()}
    monkeypatch.setattr(project_cv, "_validated_file", lambda: pytest.fail("disk cache touched"))
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    with _serving(source, tmp_path, pins=pins) as session:
        snapshot = session.client.project("demo", prepare=[SUBJECT])
        row, = session.client.evaluate("demo", snapshot.sha256, _frame(), [{"subject_id": SUBJECT}])
        assert _boxes(row) == [(60, 40, 76, 52)]
        assert snapshot.sha256 == pins["demo"]
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    with _serving(source, tmp_path, pins=pins) as session:
        session.client.project("demo")
        source.write_bytes(source.read_bytes() + b" ")
        with pytest.raises(RecognitionError, match="project_revision_not_held"):
            session.client.project("demo", prepare=[SUBJECT])
    assert source.is_file()


def test_immutable_release_requires_complete_pins(tmp_path):
    for pins in (None, {}, {"demo": "unknown"}, {"other": "a" * 64}):
        with pytest.raises(ValueError):
            ProjectRecognition({"demo": tmp_path / "project.json"}, None, pinned_projects=pins)


def test_immutable_service_ocr_uses_only_its_bound_engine(tmp_path, monkeypatch):
    from screen_selector.cv.methods.text_ocr import neural_runner

    monkeypatch.setattr(neural_runner, "neural_ocr_command_for_panel", lambda *_: pytest.fail("desktop settings"))
    source = _project(tmp_path)
    pins = {"demo": hashlib.sha256(source.read_bytes()).hexdigest()}

    def recognize(image, *, backend, timeout_sec):
        assert backend == BACKEND and timeout_sec == 12
        return dict(lines=[], rapidocr_version="test", onnxruntime_version="test", device="cpu",
                    elapsed_ms=1, inference_ms=1, model_assets=[dict(sha256="a"*64), dict(sha256="b"*64)])

    with _serving(source, tmp_path, pins=pins, reader=recognize) as session:
        result = session.client.read_text(_frame(), backend=BACKEND, timeout_sec=12)
        assert result["ocr_device"] == "cpu" and result["ocr_backend"] == BACKEND


def test_project_document_is_the_exact_revision_and_can_prepare(served):
    snapshot = served.client.project("demo")
    assert snapshot.document == served.project.read_bytes()
    assert snapshot.sha256 == hashlib.sha256(snapshot.document).hexdigest() and snapshot.prepared == ()
    assert snapshot.json()["gui_elements"][0]["name"] == "undock.button"
    assert snapshot.timeline_sources == ({"asset_id": "frame-a", "asset_revision_id": "r1",
                                          "path": "x/timeline-sources/set100/a.png"},)
    assert served.client.project("demo", prepare=[SUBJECT]).prepared == (SUBJECT,)
    with pytest.raises(RecognitionError, match="project_not_published") as refused:
        served.client.project("other")
    assert refused.value.status == 404
    with pytest.raises(RecognitionError, match="subject_missing_or_ambiguous"):
        served.client.project("demo", prepare=["no-such-element"])


@pytest.mark.parametrize("encoding", ["raw", "zstd"])
@pytest.mark.parametrize("frame_mode", ["fast", "verified"])
def test_evaluate_equals_the_local_executor(served, encoding, frame_mode):
    from automation_runtime.project_cv import prepare_project_cv

    if encoding not in framing.encodings():
        pytest.skip("zstandard is not installed")
    frame = _frame()
    client = RecognitionClient("127.0.0.1", served.port, KEY, frame_encoding=encoding, frame_mode=frame_mode)
    try:
        revision = client.project("demo").sha256
        row, = client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])
        local = prepare_project_cv(served.project, (SUBJECT,)).evaluate(SUBJECT, frame).to_dict()
        assert row["status"] == local["status"] == "ok"
        assert _boxes(row) == _boxes(local) == [(60, 40, 76, 52)]
        assert local["frame_sha256"] == hashlib.sha256(frame.tobytes()).hexdigest()
        if frame_mode == "verified":
            assert row["frame_sha256"] == local["frame_sha256"]
        else:
            assert row["frame_id"] and "frame_sha256" not in row
        assert row["project_sha256"] == revision and row["binding_sha256"] == local["binding_sha256"]
        # The client learns the published name, never a path of the server.
        assert row["project_path"] == "demo" and str(served.tmp_path) not in json.dumps(row)
        assert client.last_timing["path"] == "/evaluate" and client.last_timing["server_ms"] > 0
    finally:
        client.close()


def test_a_project_named_in_any_language_is_recognized_over_lan(tmp_path):
    project = _project(tmp_path, file="Заказы смены (копия)/Заказы смены (копия).json")
    with _serving(project, tmp_path) as served:
        revision = served.client.project("demo").sha256
        row, = served.client.evaluate("demo", revision, _frame(), [{"subject_id": SUBJECT}])
        assert row["status"] == "ok" and _boxes(row) == [(60, 40, 76, 52)]


def test_one_frame_serves_several_jobs_with_crops_hints_and_per_job_errors(verified_client):
    client = verified_client
    frame = _frame(at=(100, 70))
    revision = client.project("demo").sha256
    rows = client.evaluate("demo", revision, frame, [
        {"subject_id": SUBJECT},
        {"subject_id": SUBJECT, "crop": [90, 60, 140, 100]},
        {"subject_id": SUBJECT, "crop": [0, 0, 80, 50]},
        {"subject_id": SUBJECT, "search_hint": {"point": [108, 76]}},
        {"subject_id": "no-such-element"},
    ])
    assert _boxes(rows[0]) == [(100, 70, 116, 82)]
    # A crop is the frame the binding sees: boxes are local to it, as for the local executor.
    assert _boxes(rows[1]) == [(10, 10, 26, 22)]
    assert rows[1]["frame_sha256"] == hashlib.sha256(
        np.ascontiguousarray(frame[60:100, 90:140]).tobytes()).hexdigest()
    assert rows[2]["status"] in ("ok", "ok_empty") and _boxes(rows[2]) == []
    assert _boxes(rows[3]) == [(100, 70, 116, 82)]
    assert rows[4] == {"error": "subject_missing_or_ambiguous"}
    for bad in ([{"subject_id": SUBJECT, "crop": [0, 0, 500, 10]}], [{"subject_id": ""}], [{}]):
        with pytest.raises(RecognitionError) as refused:
            client.evaluate("demo", revision, frame, bad)
        assert refused.value.status == 400


def test_further_elements_of_one_frame_name_it_instead_of_sending_it_again(served, verified_client):
    client = verified_client
    frame = _frame(at=(100, 70))
    frame.flags.writeable = False  # frozen, as a client freezes a captured frame
    revision = client.project("demo").sha256
    first, = client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])
    assert client.last_timing["request_bytes"] > frame.nbytes
    second, = client.evaluate("demo", revision, frame,
                              [{"subject_id": SUBJECT, "crop": [90, 60, 140, 100]}])
    assert client.last_timing["request_bytes"] < 2000  # the digest travels, not the pixels
    assert _boxes(first) == [(100, 70, 116, 82)] and _boxes(second) == [(10, 10, 26, 22)]
    assert first["frame_sha256"] == hashlib.sha256(frame.tobytes()).hexdigest()
    # The server forgot the frame (restart, eviction): the client sends it again; nothing runs twice.
    served.recognition._frames.clear()
    third, = client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])
    assert _boxes(third) == _boxes(first) and client.last_timing["request_bytes"] > frame.nbytes
    # A writable array with the same bytes is hashed again and still named.
    client.evaluate("demo", revision, np.array(frame), [{"subject_id": SUBJECT}])
    assert client.last_timing["request_bytes"] < 2000
    jobs = [{"subject_id": SUBJECT}]
    head = dict(project="demo", project_sha256=revision, jobs=jobs, frame_mode="verified", frame_shape=frame.shape)
    with pytest.raises(RecognitionError, match="frame_sha256_mismatch"):
        client._ask("/evaluate", dict(head, frame=0, frame_sha256="0" * 64), [_frame(at=(10, 10))], timeout=10)
    with pytest.raises(RecognitionError, match="frame_not_held") as refused:
        client._ask("/evaluate", dict(head, frame_sha256="1" * 64), (), timeout=10)
    assert refused.value.status == 410
    assert client.status()["recognition"]["frame_hold_s"] == 30.0


@pytest.mark.parametrize("expire_during_cv", [False, True])
def test_expired_server_frame_retries_only_before_cv(served, frame_client, monkeypatch, expire_during_cv):
    from automation_runtime.project_cv import PreparedProjectCV

    client = frame_client
    revision = client.project("demo", prepare=[SUBJECT]).sha256
    original = framing.freeze_frame(_frame())
    jobs = [{"subject_id": SUBJECT}]
    client.evaluate("demo", revision, original, jobs)
    (held, _), = served.recognition._frames.values()
    assert held is not original
    expired = not expire_during_cv
    monkeypatch.setattr(framing, "frame_valid", lambda pixels: pixels is not held or not expired)
    evaluate = PreparedProjectCV.evaluate

    def expire_after_computation(self, subject, pixels, **kwargs):
        nonlocal expired
        result = evaluate(self, subject, pixels, **kwargs)
        if pixels is held:
            expired = True
        return result

    monkeypatch.setattr(PreparedProjectCV, "evaluate", expire_after_computation)
    uploads = []
    request = client._channel.request

    def record(path, body, **kwargs):
        head, _ = framing.unpack(body)
        uploads.append("frame" in head)
        try:
            return request(path, body, **kwargs)
        except RecognitionError as error:
            if not expire_during_cv:
                assert (error.status, error.code) == (410, "frame_not_held")
                assert not served.recognition._frames
            raise

    monkeypatch.setattr(client._channel, "request", record)
    if expire_during_cv:
        with pytest.raises(RecognitionError) as refused:
            client.evaluate("demo", revision, original, jobs)
        assert (refused.value.status, refused.value.code) == (422, "frame_expired")
        assert uploads == [False]
    else:
        row, = client.evaluate("demo", revision, original, jobs)
        assert _boxes(row) == [(60, 40, 76, 52)]
        assert uploads == [False, True]
    assert framing.frame_valid(original) and not framing.frame_valid(held)


@pytest.mark.parametrize("transport,encoding", [("http", "raw"), ("http", "zstd"), ("zenoh", "raw")])
def test_same_bytes_different_geometry_and_sessions(served, verified_client, transport, encoding):
    from automation_runtime.project_cv import prepare_project_cv
    from runtime.program.recognition import service_client

    if encoding not in framing.encodings():
        pytest.skip("zstandard is not installed")
    original = framing.freeze_frame(_frame())
    reshaped = original.reshape(200, 120, 3)
    digest = framing.frame_digest(original)
    assert framing.frame_digest(reshaped) == digest
    local = prepare_project_cv(served.project, (SUBJECT,))
    expected = _boxes(local.evaluate(SUBJECT, reshaped).to_dict())
    assert expected == []
    jobs = [{"subject_id": SUBJECT}]
    other = verified_client
    revision = other.project("demo", prepare=[SUBJECT]).sha256
    client = (service_client("127.0.0.1", served.port, KEY, frame_mode="verified") if transport == "zenoh" else
              RecognitionClient("127.0.0.1", served.port, KEY, frame_encoding=encoding, frame_mode="verified"))
    with closing(client):
        first, = client.evaluate("demo", revision, original, jobs)
        assert _boxes(first) == [(60, 40, 76, 52)]
        with pytest.raises(RecognitionError, match="frame_not_held") as refused:
            other._ask("/evaluate", dict(project="demo", project_sha256=revision, jobs=jobs,
                                         frame_mode="verified", frame_shape=original.shape,
                                         frame_sha256=digest), timeout=10)
        assert refused.value.status == 410
        second, = client.evaluate("demo", revision, reshaped, jobs)
        full_size = client.last_timing["request_bytes"]
        fresh, = other.evaluate("demo", revision, reshaped, jobs)
        repeated, = client.evaluate("demo", revision, reshaped, jobs)
        assert client.last_timing["request_bytes"] < full_size
        assert _boxes(second) == _boxes(fresh) == _boxes(repeated) == expected
        again, = client.evaluate("demo", revision, original, jobs)
        assert client.last_timing["request_bytes"] < full_size
        assert _boxes(again) == _boxes(first)
        assert all(row["frame_sha256"] == digest for row in (first, second, repeated, again, fresh))


def test_evaluate_rejects_incomplete_or_inconsistent_frame_before_publication(served):
    frame = _frame()
    arrays, payload = framing.encode_arrays([frame])
    route = served.recognition.routes()["/evaluate"]
    head = dict(schema=RECOGNITION_SCHEMA, timeout_s=10, project="demo",
                project_sha256=served.client.project("demo").sha256, jobs=[{"subject_id": SUBJECT}],
                cv_session="a" * 32, frame_mode="verified", frame_sha256=framing.frame_digest(frame),
                frame_shape=frame.shape)

    def reject(fields, code, *, upload=False):
        if upload:
            fields = dict(fields, arrays=arrays, frame=0)
        with pytest.raises(RouteRefusal, match=code) as refused:
            route(framing.pack(fields, payload if upload else b""), "127.0.0.1")
        assert refused.value.status == 400

    for schema in ("screph.recognition-lan.v1", "screph.recognition-lan.v2"):
        reject(dict(head, schema=schema), "schema_unsupported")
    for upload in (True, False):
        for field in ("frame_mode", "frame_shape", "cv_session", "frame_sha256"):
            reject({k: v for k, v in head.items() if k != field}, field + "_invalid", upload=upload)
        for shape in ([], [120], [True, 200], [0, 1], [1, 2, 1], [1, 2, 4], [1, 2, 3.0], [4097, 4096]):
            reject(dict(head, frame_shape=shape), "frame_shape_invalid", upload=upload)
        reject(dict(head, cv_session="z" * 32), "cv_session_invalid", upload=upload)
    reject(dict(head, frame_shape=[200, 120, 3]), "frame_shape_mismatch", upload=True)
    reject(dict(head, frame_sha256="1" * 64), "frame_sha256_mismatch", upload=True)
    reject(dict(head, source_frame_ref={}), "source_frame_ref_excludes_pixels")
    assert not served.recognition._frames


def test_invalid_array_cannot_reuse_a_confirmed_frame(frame_client):
    frame = framing.freeze_frame(_frame())
    revision = frame_client.project("demo").sha256
    jobs = [{"subject_id": SUBJECT}]
    frame_client.evaluate("demo", revision, frame, jobs)
    for invalid in (frame.view(np.int8), frame.reshape(-1), frame.reshape(120, 150, 4)):
        with pytest.raises(ValueError, match="frame_requires_bgr_or_gray_uint8"):
            frame_client.evaluate("demo", revision, invalid, jobs)


def test_client_sends_new_geometry_immediately_and_expires_confirmations(monkeypatch):
    now = 0.
    uploads = []
    client = RecognitionClient("127.0.0.1", 47631, KEY, frame_mode="verified", clock=lambda: now)

    def confirm(path, body, *, timeout):
        head, payload = framing.unpack(body)
        uploads.append((head["frame_shape"], bool(payload)))
        return dict(schema=RECOGNITION_SCHEMA, results=[{"frame_sha256": head["frame_sha256"]}], frame_held=True), b""

    monkeypatch.setattr(client._channel, "request", confirm)
    pixels = _frame()
    alternate = pixels.reshape(200, 120, 3)
    for now, frame in [(0, pixels), (1, alternate), (19, pixels), (21, alternate)]:
        client.evaluate("demo", "a" * 64, frame, [{"subject_id": SUBJECT}])
    # No speculative miss for a new geometry. Its own confirmation expires at 20 s.
    assert uploads == [([120, 200, 3], True), ([200, 120, 3], True),
                       ([120, 200, 3], False), ([200, 120, 3], True)]


def test_client_discards_result_when_input_expires_while_using_a_reference(monkeypatch):
    client = RecognitionClient("127.0.0.1", 47631, KEY, frame_mode="verified")
    image = _frame()
    uploads = []
    valid = True

    def respond(path, body, **kwargs):
        nonlocal valid
        head, _ = framing.unpack(body)
        uploads.append("frame" in head)
        valid = len(uploads) == 1
        return dict(schema=RECOGNITION_SCHEMA, results=[{"frame_sha256": head["frame_sha256"]}], frame_held=True), b""

    monkeypatch.setattr(framing, "frame_valid", lambda pixels: valid)
    monkeypatch.setattr(client._channel, "request", respond)
    with closing(client):
        client.evaluate("demo", "a" * 64, image, [{"subject_id": SUBJECT}])
        for _ in range(2):  # Lost during the reference call, then already invalid before lookup.
            with pytest.raises(RecognitionError, match="frame_expired"):
                client.evaluate("demo", "a" * 64, image, [{"subject_id": SUBJECT}])
    assert uploads == [True, False]


def test_a_running_client_keeps_its_revision_after_a_publication(served):
    frame = framing.freeze_frame(_frame())
    first = served.client.project("demo")
    document = json.loads(served.project.read_text(encoding="utf-8"))
    document["gui_elements"][0]["name"] = "renamed.button"
    served.project.write_text(json.dumps(document), encoding="utf-8")
    second = served.client.project("demo")
    assert second.sha256 != first.sha256 and second.json()["gui_elements"][0]["name"] == "renamed.button"
    # Further elements are prepared on the pinned revision, not on the new publication.
    pinned = served.client.project("demo", prepare=[SUBJECT], revision=first.sha256)
    assert pinned.sha256 == first.sha256 and pinned.document == first.document and pinned.prepared == (SUBJECT,)
    with pytest.raises(ProjectChanged):
        served.client.project("demo", revision="e" * 64)
    # The revision a client started with is still evaluated as it was.
    for revision in (first.sha256, second.sha256):
        row, = served.client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])
        assert _boxes(row) == [(60, 40, 76, 52)] and row["project_sha256"] == revision
    with pytest.raises(ProjectChanged) as changed:
        served.client.evaluate("demo", "f" * 64, frame, [{"subject_id": SUBJECT}])
    assert changed.value.status == 409 and changed.value.code == "project_revision_not_held"
    # Snapshots are private copies and disappear with the server.
    copies = list((served.tmp_path / "snapshots").glob("*/markup.json"))
    assert len(copies) == 2
    served.recognition.close()
    assert not list((served.tmp_path / "snapshots").glob("*/markup.json"))


def test_a_restarted_server_serves_the_pinned_revision_while_the_file_is_unchanged(served):
    frame = framing.freeze_frame(_frame())
    revision = served.client.project("demo", prepare=[SUBJECT]).sha256
    served.client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])

    def restart():  # what a new server process knows: the published paths, nothing else
        served.recognition._revisions["demo"].clear()
        served.recognition._frames.clear()

    restart()
    row, = served.client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])
    assert _boxes(row) == [(60, 40, 76, 52)] and row["project_sha256"] == revision
    assert served.client.project("demo", prepare=[SUBJECT], revision=revision).prepared == (SUBJECT,)
    # A publication made before the restart is a different document: the client is told.
    document = json.loads(served.project.read_text(encoding="utf-8"))
    document["gui_elements"][0]["name"] = "renamed.button"
    served.project.write_text(json.dumps(document), encoding="utf-8")
    restart()
    with pytest.raises(ProjectChanged):
        served.client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])


def test_a_document_the_client_holds_is_not_downloaded_again(served, monkeypatch):
    replies = []
    request = served.client._channel.request

    def recording(path, body, **kwargs):
        value, payload = request(path, body, **kwargs)
        replies.append((value.get("document_omitted"), len(payload)))
        return value, payload

    monkeypatch.setattr(served.client._channel, "request", recording)
    first = served.client.project("demo")
    prepared = served.client.project("demo", prepare=[SUBJECT], revision=first.sha256)
    again = served.client.project("demo")
    assert replies == [(None, len(first.document)), (True, 0), (True, 0)]
    assert prepared.document == again.document == first.document and prepared.prepared == (SUBJECT,)
    # A new publication is downloaded and replaces the held document.
    document = json.loads(served.project.read_text(encoding="utf-8"))
    document["gui_elements"][0]["name"] = "renamed.button"
    served.project.write_text(json.dumps(document), encoding="utf-8")
    second = served.client.project("demo")
    assert second.sha256 != first.sha256 and replies[-1] == (None, len(second.document))
    # A held document of another revision does not stand in for the one asked for.
    served.client._documents["demo"] = ("a" * 64, b"stale")
    assert served.client.project("demo").document == second.document
    with pytest.raises(RecognitionError, match="known_sha256_invalid"):
        served.client._ask("/project", dict(project="demo", prepare=[], known_sha256="xyz"), timeout=10)


def test_a_client_closing_its_connection_is_not_logged_as_a_server_error(served, capsys):
    for error in (ConnectionResetError(10054, "reset by peer"), ValueError("handler failed")):
        try:
            raise error
        except Exception:
            served.server.handle_error(None, ("127.0.0.1", 50000))
    logged = capsys.readouterr().err
    assert "ConnectionResetError" not in logged and "ValueError: handler failed" in logged


def test_preflight_runs_on_a_source_image_of_the_project_that_never_leaves_the_server(served):
    from automation_runtime.project_cv import prepare_project_cv

    frame = _frame(at=(100, 70))
    image = served.project.parent / "markup_artifacts" / "frames" / "base.png"
    image.parent.mkdir(parents=True)
    Image.fromarray(frame[:, :, ::-1]).save(image)
    reference = {"asset_id": "frame-a", "asset_revision_id": "r1", "source_frame_ordinal": 0}
    document = json.loads(served.project.read_text(encoding="utf-8"))
    def source(identity, path, digest, **extra):
        return {"id": identity, "source_screenshot_id": identity, "kind": "full_source_image",
                "role": "base_screenshot", "source_kind": "canvas", "ref": path, "artifact_ref": path,
                "path": path, "mime": "image/png", "sha256": digest, "size_px": {"w": 200, "h": 120}, **extra}

    document["source_images"] = [
        source("shot_a", "markup_artifacts/frames/base.png", hashlib.sha256(image.read_bytes()).hexdigest(),
               source_frame_ref=reference),
        source("shot_b", "../outside.png", "0" * 64, source_frame_ref={**reference, "asset_id": "frame-b"}),
        source("shot_c", "markup_artifacts/frames/base.png", "0" * 64),
    ]
    served.project.write_text(json.dumps(document), encoding="utf-8")
    revision = served.client.project("demo").sha256
    row, missing = served.client.evaluate_source_frame("demo", revision, reference, [SUBJECT, "no-such-element"])
    local = prepare_project_cv(served.project, (SUBJECT,)).evaluate(SUBJECT, image).to_dict()
    assert row["status"] == "ok" and _boxes(row) == _boxes(local) == [(100, 70, 116, 82)]
    assert row["frame_sha256"] == local["frame_sha256"] and missing == {"error": "subject_missing_or_ambiguous"}
    assert served.client.last_timing["request_bytes"] < 2000  # a reference travels, not pixels
    for bad, code in (({**reference, "asset_id": "frame-z"}, "source_frame_missing_or_ambiguous"),
                      ({**reference, "asset_id": "frame-b"}, "source_image_not_project_local"),
                      ({"asset_id": ""}, "source_frame_ref_invalid")):
        with pytest.raises(RecognitionError, match=code) as refused:
            served.client.evaluate_source_frame("demo", revision, bad, [SUBJECT])
        assert refused.value.status == 400
    # The document pins the image: a replaced file is refused, not evaluated.
    Image.fromarray(_frame(at=(10, 10))[:, :, ::-1]).save(image)
    with pytest.raises(ProjectChanged, match="source_image_changed"):
        served.client.evaluate_source_frame("demo", revision, reference, [SUBJECT])


def test_saved_python_steps_are_never_executed_for_a_client(served):
    from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
    from screen_selector.cv.programmable.contracts import default_params, publish_source

    document = json.loads(served.project.read_text(encoding="utf-8"))
    binding = document["gui_elements"][0]["properties"]["cv_compute_binding"]
    params = default_params("python_code")
    params["contract"] = {"version": 1, "inputs": [{"key": "image", "kind": "image"}],
                          "outputs": [{"key": "image", "kind": "image"}]}
    params = publish_source(params, "def process(inputs):\n    return {'image': inputs['image']}\n")
    params["trusted_code"] = True  # Reviewed code is still not replayed for a network client.
    binding.update(mode="Pipeline", ui_mode="pipeline_linear", params={},
                   pipeline=serialize_pipeline_spec(PipelineSpec(steps=[new_step("python_code", params)])))
    served.project.write_text(json.dumps(document), encoding="utf-8")
    revision = served.client.project("demo").sha256
    row, = served.client.evaluate("demo", revision, _frame(), [{"subject_id": SUBJECT}])
    assert row == {"error": "custom_execution_not_authorized"}


def test_explicit_method_runs_with_client_parameters_and_only_listed_modes(served):
    from screen_selector.cv.reference_assets import PIXELS_KEY, PREFIX

    frame = _frame(at=(30, 20))
    identity = {"runtime_frame_sha256": "c" * 64, "subject_id": "sign"}
    reference = PREFIX + "c" * 64
    # Template pixels travel with the request, as the frozen references of a local caller.
    params = {"template_path": reference, "threshold": 0.95, "top_k": 5,
              PIXELS_KEY: {reference: _template()}}
    result = served.client.explicit(frame, mode="Template-Match", params=params, input_identity=identity,
                                    want_mask=True)
    assert result["status"] == "ok" and result["source_identity"] == identity
    hit, = result["detections"]
    assert hit["bbox"] == [30, 20, 46, 32] and hit["score"] >= 0.95
    assert result["mask"] is None or result["mask"].shape == frame.shape[:2]
    for mode in ("AIRequest", "Pipeline", "Text OCR"):
        with pytest.raises(RecognitionError, match="mode_not_served") as refused:
            served.client.explicit(frame, mode=mode, params={})
        assert refused.value.status == 400
    # A reference is pixels of the request: the server never opens a file a client names.
    local_file = served.tmp_path / "on-server.png"
    Image.fromarray(_template()[:, :, ::-1]).save(local_file)
    for sneaky in ({"template_path": str(local_file)}, {"template_path": reference},
                   {"template_path": reference, PIXELS_KEY: {reference: "not pixels"}},
                   {"reference_path": str(local_file)}):
        with pytest.raises(RecognitionError, match="reference_pixels_required") as refused:
            served.client.explicit(frame, mode="Template-Match", params=sneaky)
        assert refused.value.status == 400


def test_a_program_without_screph_sends_a_reference_image_with_the_client_helper(served):
    from screen_selector.cv.reference_assets import PIXELS_KEY, PREFIX
    from screph_client import REFERENCE_PIXELS_KEY, REFERENCE_PREFIX, with_reference_pixels

    # The client's constants are the convention of Screph's own reference reader.
    assert (REFERENCE_PREFIX, REFERENCE_PIXELS_KEY) == (PREFIX, PIXELS_KEY)
    frame = _frame(at=(30, 20))
    params = with_reference_pixels({"threshold": 0.95, "top_k": 5}, _template())
    assert params["template_path"].startswith(PREFIX) and set(params[PIXELS_KEY]) == {params["template_path"]}
    result = served.client.explicit(frame, mode="Template-Match", params=params)
    hit, = result["detections"]
    assert result["status"] == "ok" and hit["bbox"] == [30, 20, 46, 32]
    with pytest.raises(ValueError):
        with_reference_pixels({}, np.zeros((4, 4), np.float32))


def test_template_matching_equals_the_local_function(served):
    from automation_runtime import match_template_image

    frame = _frame(at=(120, 90))
    remote = served.client.match_template(frame, _template(), threshold=0.95, top_k=3)
    local = match_template_image(frame, _template(), threshold=0.95, top_k=3)
    assert remote == json.loads(json.dumps(local)) and remote["matches"][0]["rect"] == [120, 90, 16, 12]
    with pytest.raises(RecognitionError) as refused:
        served.client.match_template(frame, _template(), threshold=3.0)
    assert refused.value.status == 400


def test_text_recipe_runs_the_text_method_of_the_server(served, monkeypatch):
    seen = {}

    def run_text_ocr(image, params, *, timeout_sec, neural_recognizer):
        seen.update(shape=image.shape, params=params.to_dict(), timeout=timeout_sec,
                    recognizer=neural_recognizer(image, backend=params.backend))
        return None, [], {"ocr_backend": params.backend, "ocr_data": [{"text": "Undock", "conf": 97.0,
                                                                        "box": [1, 2, 30, 9]}]}, None

    monkeypatch.setattr("screen_selector.cv.methods.text_ocr.runner.run_text_ocr", run_text_ocr)
    crop = np.zeros((20, 64, 3), np.uint8)
    metrics = served.client.read_text(crop, backend=BACKEND, scale=2, conf_min=40, timeout_sec=12)
    assert metrics["ocr_data"] == [{"text": "Undock", "conf": 97.0, "box": [1, 2, 30, 9]}]
    assert seen["shape"] == (20, 64, 3) and seen["timeout"] == 12 and seen["recognizer"] == {"lines": []}
    assert (seen["params"]["backend"], seen["params"]["scale"], seen["params"]["language"]) == (BACKEND, 2, "eng")
    with pytest.raises(RecognitionError, match="backend is not served"):
        served.client.read_text(crop, backend="unknown")


@pytest.mark.parametrize("native_buffer", [False, True])
def test_http_sends_the_original_pixels_after_clock_correction(served, monkeypatch, native_buffer):
    from screph_client import transport
    from screph_client.contracts import sign

    client = served.client
    revision = client.project("demo").sha256
    image = _frame()
    owner = image.tobytes()
    if native_buffer:
        from runtime.transport import zenoh_link
        owner = zenoh_link._lib().ZBytes(owner)
    frame = np.frombuffer(memoryview(owner), np.uint8).reshape(image.shape)
    writes = []
    send = transport._Connection.send

    def observe(connection, chunk):
        writes.append(chunk)
        return send(connection, chunk)

    monkeypatch.setattr(transport._Connection, "send", observe)
    client._channel._clock_offset = -3600
    row, = client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}])
    assert _boxes(row) == [(60, 40, 76, 52)]
    assert len(writes) == 6  # HTTP headers, framed JSON and the same pixels on each try.
    for http, header, pixels in (writes[:3], writes[3:]):
        assert pixels is owner or (isinstance(pixels, memoryview) and pixels.obj is owner)
        assert b"transfer-encoding:" not in http.lower()
        assert f"Content-Length: {len(header) + len(pixels)}\r\n".encode() in http
        head, rest = framing.unpack(header)
        assert not rest
        contiguous = framing.pack(head, pixels)
        assert sign(KEY, "/evaluate", "1.5", "", (header, pixels)) == sign(KEY, "/evaluate", "1.5", "", contiguous)
        assert len(contiguous) == client.last_timing["request_bytes"]
    assert writes[2] is writes[5]


def test_requests_are_signed_and_wait_inside_their_deadline(served):
    frame = _frame()
    stranger = RecognitionClient("127.0.0.1", served.port, b"x" * 48)
    with pytest.raises(RecognitionError) as refused:
        stranger.match_template(frame, _template())
    assert refused.value.status == 403 and not isinstance(refused.value, RecognitionUnavailable)
    stranger.close()
    # One evaluation at a time: a busy server answers within the request deadline.
    assert served.recognition._lock.acquire()
    try:
        with pytest.raises(RecognitionError, match="server_busy_beyond_deadline") as busy:
            served.client.match_template(frame, _template(), timeout_sec=1)
        assert busy.value.status == 503
    finally:
        served.recognition._lock.release()
    assert served.client.match_template(frame, _template())["matches"]


def test_one_clients_preparation_does_not_hold_another_clients_evaluation(served, monkeypatch):
    # Two clients on one server: a long preparation of one must not hold the calls of the other.
    from automation_runtime import project_cv

    frame = _frame()
    revision = served.client.project("demo", prepare=[SUBJECT]).sha256
    original, entered, release = project_cv.prepare_project_cv, threading.Event(), threading.Event()

    def slow(path, subjects, **kwargs):
        if "no-such-element" in subjects:
            entered.set()
            release.wait(10)
        return original(path, subjects, **kwargs)

    monkeypatch.setattr(project_cv, "prepare_project_cv", slow)
    starting = RecognitionClient("127.0.0.1", served.port, KEY)
    outcome = []

    def start_scenario():
        try:
            starting.project("demo", prepare=["no-such-element"])
        except RecognitionError as error:
            outcome.append(error)

    thread = threading.Thread(target=start_scenario)
    thread.start()
    try:
        assert entered.wait(10)
        # The other client is preparing; the execution lock is free and evaluation goes on.
        assert served.recognition._lock.acquire(blocking=False)
        served.recognition._lock.release()
        row, = served.client.evaluate("demo", revision, frame, [{"subject_id": SUBJECT}], timeout_sec=5)
        assert _boxes(row) == [(60, 40, 76, 52)]
        # A first evaluation of another element waits for the preparation in progress, not for its own.
        assert thread.is_alive()
    finally:
        release.set()
        thread.join(10)
        starting.close()
    assert outcome and outcome[0].status == 400 and "subject_missing_or_ambiguous" in str(outcome[0])


def test_frame_eviction_by_address_global_lru_and_idle_time(served, monkeypatch):
    now = 0.
    monkeypatch.setattr(served.recognition, "_clock", lambda: now)
    route = served.recognition.routes()["/evaluate"]
    frame = np.zeros((32, 40), dtype=np.uint8)
    arrays, payload = framing.encode_arrays([frame])
    head = dict(schema=RECOGNITION_SCHEMA, timeout_s=10, project="demo",
                project_sha256=served.client.project("demo").sha256, jobs=[{"subject_id": SUBJECT}],
                frame_mode="verified", frame_sha256=framing.frame_digest(frame), frame_shape=frame.shape)

    def evaluate(address, session, *, upload=False):
        fields = dict(head, cv_session=f"{session:032x}")
        if upload:
            fields.update(frame=0, arrays=arrays)
        result, _ = route(framing.pack(fields, payload if upload else b""), address)
        assert result["frame_held"]

    def evicted(address, session):
        with pytest.raises(RouteRefusal, match="frame_not_held") as refused:
            evaluate(address, session)
        assert refused.value.status == 410

    a, b, c = "192.168.1.1", "192.168.1.2", "192.168.1.3"
    evaluate(a, 0, upload=True)
    evicted(b, 0)
    for session in range(9):
        evaluate(b, session, upload=True)
    evicted(b, 0)  # Eight frames per IP across all sessions.
    evaluate(a, 0)
    for session in range(8):
        evaluate(c, session, upload=True)
    evicted(b, 1)  # Seventeenth frame evicts the oldest globally.
    evaluate(b, 2)
    now = 29.
    evaluate(a, 0)
    now = 30.
    evicted(b, 2)
    evaluate(a, 0)  # Last access refreshed this entry.


@pytest.mark.parametrize("failure,expected_uploads", [
    (RecognitionError("missing", status=410, payload={"error": "frame_not_held"}), [False, True]),
    (RecognitionError("different status", status=503, payload={"error": "frame_not_held"}), [False]),
    (RecognitionError("different code", status=410, payload={"error": "other"}), [False]),
    (RecognitionUnavailable("delivery interrupted"), [False]),
])
def test_only_confirmed_reference_miss_allows_one_upload(frame_client, monkeypatch, failure, expected_uploads):
    client = frame_client
    revision = client.project("demo").sha256
    frame = framing.freeze_frame(_frame())
    jobs = [{"subject_id": SUBJECT}]
    client.evaluate("demo", revision, frame, jobs)
    uploads = []

    def refuse(path, body, *, timeout):
        head, _ = framing.unpack(body)
        uploads.append("frame" in head)
        raise failure

    monkeypatch.setattr(client._channel, "request", refuse)
    with pytest.raises(RecognitionError) as refused:
        client.evaluate("demo", revision, frame, jobs)
    assert refused.value is failure and uploads == expected_uploads


@pytest.mark.parametrize("encoding", ["raw", "zstd"])
def test_unreachable_server_fails_and_is_not_asked_again_for_a_while(encoding, monkeypatch):
    monkeypatch.setattr("screph_client.recognition.encodings", lambda: ("raw", "zstd"))
    now = [10.0]
    client = RecognitionClient("127.0.0.1", _free_port(), KEY, frame_encoding=encoding, clock=lambda: now[0])
    with pytest.raises(RecognitionUnavailable, match="did not answer"):
        client.match_template(_frame(), _template())
    with pytest.raises(RecognitionUnavailable, match="skipped after a recent failure"):
        client.project("demo")
    now[0] += RETRY_AFTER_S + 1
    with pytest.raises(RecognitionUnavailable, match="did not answer"):
        client.project("demo")
    client.close()


@pytest.mark.parametrize("layout", ["partial", "mixed", "dense"])
def test_raw_payload_copies_only_selected_bytes_into_the_final_buffer(layout, monkeypatch):
    original = np.arange(12 * 16 * 3, dtype=np.uint8).reshape(12, 16, 3)
    arrays = {"partial": [original[1:9, 2:8]],
              "mixed": [original[1:9, 2:8], original[2:4], original[8:2:-1, 2:9:2, 1], original[0, ::3, 0]],
              "dense": [original[:2], original[-2:]]}[layout]
    expected = [a.copy() for a in arrays]
    allocations = []

    class Tracked(framing.BytesIO):
        def getbuffer(self):
            view = super().getbuffer()
            allocations.append(np.frombuffer(view, np.uint8).__array_interface__["data"][0])
            return view

    monkeypatch.setattr(framing, "BytesIO", Tracked)
    with monkeypatch.context() as patch:
        patch.setattr(np, "ascontiguousarray", lambda *a, **k: pytest.fail("intermediate crop allocation"))
        descriptors, body = framing.encode_arrays(arrays)
    original.fill(0)
    assert type(body) is bytes and body == b"".join(a.tobytes() for a in expected)
    flat = np.frombuffer(body, np.uint8)
    if layout != "dense":
        assert allocations == [flat.__array_interface__["data"][0]]
    else:
        assert not allocations
    decoded = framing.decode_arrays(descriptors, body)
    assert len(decoded) == len(expected)
    for result, reference in zip(decoded, expected):
        assert np.array_equal(result, reference)
        assert not result.flags.writeable and np.shares_memory(result, flat)


def test_framing_checks_zstd_size_before_decode_and_requires_one_complete_frame():
    zstd = pytest.importorskip("zstandard")
    descriptor, body = framing.encode_arrays([np.zeros((2, 2, 3), dtype=np.uint8)], encoding="zstd")
    for wrong in (body + b"x", body + body, zstd.ZstdCompressor().compress(bytes(13))):
        with pytest.raises(RecognitionError):
            framing.decode_arrays([dict(descriptor[0], length=len(wrong))], wrong)


def test_framing_refuses_bodies_that_do_not_match_their_descriptors():
    arrays = [np.arange(24, dtype=np.uint8).reshape(2, 4, 3), np.ones((3, 5), np.uint8)]
    descriptors, payload = framing.encode_arrays(arrays)
    restored = framing.decode_arrays(descriptors, payload)
    assert all(np.array_equal(a, b) and not b.flags.writeable for a, b in zip(arrays, restored))
    head, body = framing.unpack(framing.pack({"arrays": descriptors}, payload))
    assert head == {"arrays": descriptors} and bytes(body) == payload
    for broken in (payload[:-1], payload + b"x"):
        with pytest.raises(RecognitionError):
            framing.decode_arrays(descriptors, broken)
    with pytest.raises(RecognitionError):
        framing.decode_arrays([{"shape": [2, 2], "encoding": "lzma", "length": 4}], b"abcd")
    with pytest.raises(RecognitionError):
        framing.unpack(b"\x00\x00\x10\x00{}")
    with pytest.raises(ValueError):
        framing.encode_arrays([np.zeros((2, 2), np.float32)])


def test_published_projects_are_named_absolute_paths(tmp_path):
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    assert parse_projects(f"my-bot={first}; lab.v2 = \"{second}\"") == {"my-bot": first, "lab.v2": second}
    assert parse_projects("") == {}
    for bad in ("project.json", "bot=relative.json", f"bad name={first}", f"a={first};a={second}"):
        with pytest.raises(ValueError):
            parse_projects(bad)


def test_client_key_file_never_holds_the_key_in_plain_text_on_windows(tmp_path, monkeypatch):
    import os
    from screph_client import keys

    monkeypatch.setenv(keys.KEY_FILE_ENV, str(tmp_path / "store" / "shared_key.bin"))
    with pytest.raises(RecognitionConfigurationError):
        keys.read_shared_key()
    with pytest.raises(RecognitionConfigurationError):
        keys.store_shared_key("short")
    secret = "s" * 40
    path = keys.store_shared_key(secret)
    assert keys.read_shared_key() == secret.encode()
    if os.name == "nt":
        assert secret.encode() not in path.read_bytes()
    assert keys.delete_shared_key() and not keys.delete_shared_key()

def test_runtime_loopback_is_opt_in_and_does_not_change_lan_permissions(monkeypatch):
    from types import SimpleNamespace
    from automation_runtime.recognition_lan_server import _listeners, main

    config = SimpleNamespace(bind_address="10.0.0.1", allowed_clients="10.0.0.2")
    monkeypatch.setattr("vision.ocr_lan_server.local_ipv4_addresses", lambda: ["10.0.0.1", "127.0.0.1"])
    lan = [("10.0.0.1", "10.0.0.2")]
    assert _listeners(config, False) == lan
    assert _listeners(config, True) == [*lan, ("127.0.0.1", "127.0.0.1")]
    config.bind_address = "127.0.0.1"
    assert _listeners(config, True) == [("127.0.0.1", "127.0.0.1")]
    with pytest.raises(SystemExit) as invalid:
        main(["--parent-pid", "123", "--runtime-loopback"])
    assert invalid.value.code == 2


def test_runtime_data_ports_belong_to_listener(served):
    from runtime.program.recognition import service_client

    assert recognition_listener("192.0.2.1", served.port) is None
    data_port = _free_port()
    for rejected in ([served.port], [data_port, data_port], [0], [65536], [True]):
        with pytest.raises(RecognitionConfigurationError):
            recognition_listener("127.0.0.1", served.port, rejected)
    served.server.runtime_open = recognition_listener("127.0.0.1", served.port, [data_port])
    client = service_client("127.0.0.1", served.port, KEY)
    try:
        assert str(client._channel.peer.session.info.links()[0].dst).startswith(f"tls/127.0.0.1:{data_port}")
        with pytest.raises(RecognitionError) as busy:
            service_client("127.0.0.1", served.port, KEY)
        assert busy.value.status == 503
        assert client.status()["recognition"]["lifecycle"] == "standalone"
    finally:
        client.close()


@pytest.mark.parametrize("native_buffer", [False, True])
@pytest.mark.parametrize("frame_mode", ["fast", "verified"])
def test_runtime_recognition_private_peer_and_frame_identity(served, native_buffer, frame_mode):
    from runtime.transport import zenoh_link
    from runtime.program.recognition import service_client

    with pytest.raises(RecognitionError):
        service_client("127.0.0.1", served.port, b"x" * 48)
    c = service_client("127.0.0.1", served.port, KEY, frame_mode=frame_mode)
    try:
        assert c.status()["recognition"]["lifecycle"] == "standalone"
        rev = c.project("demo").sha256
        frame = _frame()
        if native_buffer:
            native = zenoh_link._lib().ZBytes(frame.tobytes())
            frame = np.frombuffer(memoryview(native), np.uint8).reshape(frame.shape)
            assert framing.encode_arrays([frame])[1].obj is native
        else:
            frame.setflags(write=False)
        row, = c.evaluate("demo", rev, frame, [{"subject_id": SUBJECT}])
        assert row["project_sha256"] == rev
        if frame_mode == "verified":
            assert row["frame_sha256"] == hashlib.sha256(frame).hexdigest()
        else:
            assert row["frame_id"] and "frame_sha256" not in row
        assert _boxes(row) == [(60, 40, 76, 52)]
        with pytest.raises(RecognitionError):
            c.project("unpublished")
        served.server.stopping.set()
        c._channel.peer.close()
        with pytest.raises(RecognitionUnavailable):
            c.status()
    finally:
        c.close()


def test_short_call_from_same_address_finishes_during_another_clients_batch(served, monkeypatch):
    from automation_runtime.project_cv import PreparedProjectCV
    frame = _frame()
    revision = served.client.project("demo", prepare=[SUBJECT]).sha256
    other = RecognitionClient("127.0.0.1", served.port, KEY)
    entered, release = threading.Event(), threading.Event()
    real = PreparedProjectCV.evaluate

    def slow(self, subject, pixels, **kw):
        if subject == SUBJECT and pixels.shape == frame.shape:
            entered.set()
            assert release.wait(10)
        return real(self, subject, pixels, **kw)

    monkeypatch.setattr(PreparedProjectCV, "evaluate", slow)
    result = []
    thread = threading.Thread(target=lambda: result.extend(served.client.evaluate(
        "demo", revision, frame, [{"subject_id": SUBJECT}, {"subject_id": "absent"}])))
    thread.start()
    try:
        assert entered.wait(5)
        quick, = other.evaluate("demo", revision, frame, [{"subject_id": SUBJECT, "crop": [0, 0, 110, 75]}],
                                timeout_sec=3)
        assert _boxes(quick) and thread.is_alive()
        assert other.last_timing["worker_wait_ms"] >= 0
        assert len(other.last_timing["request_id"]) == 16
    finally:
        release.set()
        thread.join(10)
        other.close()
    assert _boxes(result[0]) and result[1].get("error")


def test_initial_state_lock_is_in_client_queue_time(served, monkeypatch):
    # A cached subject still waits for the revision lookup before the service admits any CV jobs.
    from automation_runtime import recognition_service
    entered = threading.Event()
    real = recognition_service.ProjectRecognition._locked

    def before_lookup(self, *args, **kwargs):
        entered.set()
        return real(self, *args, **kwargs)

    revision = served.client.project("demo", prepare=[SUBJECT]).sha256
    monkeypatch.setattr(recognition_service.ProjectRecognition, "_locked", before_lookup)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(1) as callers:
        with served.recognition._lock:
            job = callers.submit(served.client.evaluate, "demo", revision, _frame(), [{"subject_id": SUBJECT}])
            assert entered.wait(5)
            threading.Event().wait(.080)
        assert _boxes(job.result(4)[0])
    timing = served.client.last_timing
    assert timing["state_wait_ms"] >= 65
    assert timing["prepare_wait_ms"] == 0
    assert timing["queue_ms"] == pytest.approx(sum(timing[k] for k in
        ("state_wait_ms", "prepare_wait_ms", "worker_wait_ms")))


def test_close_keeps_project_directory_until_running_jobs_leave(served, monkeypatch):
    from automation_runtime.project_cv import PreparedProjectCV
    from concurrent.futures import ThreadPoolExecutor
    revision = served.client.project("demo", prepare=[SUBJECT]).sha256
    pinned = served.recognition._held("demo", revision)
    real = PreparedProjectCV.evaluate
    entered, finish = threading.Event(), threading.Event()

    def hold(self, *args, **kwargs):
        entered.set()
        assert finish.wait(5)
        assert pinned.directory.is_dir()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(PreparedProjectCV, "evaluate", hold)
    with ThreadPoolExecutor(2) as callers:
        active = callers.submit(served.client.evaluate, "demo", revision, _frame(), [{"subject_id": SUBJECT}])
        try:
            assert entered.wait(5)
            stopping = callers.submit(served.recognition.close)
            assert pinned.readers == 1 and pinned.directory.is_dir()
        finally:
            finish.set()
        assert _boxes(active.result(5)[0])
        stopping.result(5)
    assert not pinned.directory.exists()
