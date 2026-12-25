"""Graph crops must keep per-subject material identity across frame changes."""
from copy import deepcopy
import hashlib
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.domain.features import (
    FeatureGeometry, FeatureKind, FeaturePoint, ImagePrimitiveFeature,
)
from screen_selector.selector.persistence.source_material_identity import image_identity
from screen_selector.selector.ui.info_panel.graph_node_thumbnails import (
    GraphNodeThumbnailProvider, subject_source_row, GRAPH_THUMBNAIL_PENDING,
)


_PROVIDERS = []


@pytest.fixture(autouse=True)
def _close_providers(qtbot):
    yield
    for provider in _PROVIDERS:
        provider.close()
    _PROVIDERS.clear()


def _ready(provider, node_id, qtbot):
    image = provider(node_id)
    if image is GRAPH_THUMBNAIL_PENDING:
        qtbot.waitUntil(lambda: provider._active is None and not provider._queue, timeout=5000)
        image = provider(node_id)
    assert image is not GRAPH_THUMBNAIL_PENDING
    return image


def _material(tmp_path, identifier, color):
    image = QImage(12, 10, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    path = tmp_path / f"{identifier}.png"
    assert image.save(str(path), "PNG")
    return dict(id=identifier, path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        size_px=dict(w=12, h=10), preview_image_sha256=image_identity(image),
        source_frame_ref=dict(asset_id=identifier, asset_revision_id="rev", source_frame_ordinal=0))


def _feature(row, *, identifier="f", kind=FeatureKind.REGION, shape="rect"):
    return ImagePrimitiveFeature(kind=kind, id=identifier,
        geometry=None if kind == FeatureKind.PIXEL else FeatureGeometry(
            type=shape, bbox=dict(x=2, y=3, w=6, h=4), source_size=(12, 10),
            source_revision=row["preview_image_sha256"]),
        point=FeaturePoint(3, 4) if kind == FeatureKind.PIXEL else None,
        properties=dict(geometry_source_ref=f'{row["id"]}@rev',
            geometry_source_frame_ref=f'{row["id"]}@rev:0',
            geometry_source_sha256=row["preview_image_sha256"]),
        source=dict(source_image_id=row["id"], source_image_ref=row["path"],
                    source_image_sha256=row["sha256"]))


def _provider(tmp_path, rows, features, **kwargs):
    context = {"source_images": rows}
    manager = SimpleNamespace(current_project_dir=str(tmp_path), current_artifact_root_rel="",
        get_current_capture_context=lambda: context)
    canvas = SimpleNamespace(elements_cache={}, features_cache={f.id: f for f in features},
        data_manager=manager, _project_generation=1,
        image_source=SimpleNamespace(image=QImage(20, 20, QImage.Format.Format_RGBA8888)))
    provider = GraphNodeThumbnailProvider(SimpleNamespace(canvas_controller=canvas), **kwargs)
    _PROVIDERS.append(provider)
    return provider, canvas


def test_each_node_uses_own_frame_lazily_and_lru_is_bounded(tmp_path, monkeypatch, qtbot):
    rows = [_material(tmp_path, "red", "red"), _material(tmp_path, "blue", "blue")]
    features = [_feature(row, identifier=row["id"]) for row in rows]
    import screen_selector.selector.ui.info_panel.graph_node_thumbnails as module
    reads = []
    original = module.read_verified_source_material
    def read(path, **kwargs):
        reads.append(path.name)
        return original(path, **kwargs)
    monkeypatch.setattr(module, "read_verified_source_material", read)
    provider, canvas = _provider(tmp_path, rows, features, max_sources=1)
    assert reads == []
    assert _ready(provider, "red", qtbot).pixelColor(0, 0) == QColor("red")
    assert _ready(provider, "red", qtbot).size().toTuple() == (6, 4)
    assert reads == ["red.png"]
    assert _ready(provider, "blue", qtbot).pixelColor(0, 0) == QColor("blue")
    assert len(provider._sources) == 1
    assert provider._cached_bytes <= provider.max_bytes
    canvas.image_source.image.fill(QColor("green"))
    assert _ready(provider, "red", qtbot).pixelColor(0, 0) == QColor("red")
    assert reads == ["red.png", "blue.png"]  # Ready crop survives source-image eviction.
    canvas._project_generation += 1
    assert _ready(provider, "red", qtbot) is not None
    assert len(reads) == 3


def test_derived_cache_is_bounded_and_does_not_share_mutable_images(tmp_path, qtbot):
    rows = [_material(tmp_path, str(index), color) for index, color in enumerate(("red", "green", "blue"))]
    features = [_feature(row, identifier=row["id"]) for row in rows]
    provider, _ = _provider(tmp_path, rows, features, max_sources=1, max_thumbnails=2,
                            max_thumbnail_bytes=2 * 6 * 4 * 4)
    for index in range(3):
        assert _ready(provider, str(index), qtbot) is not None
    assert len(provider._thumbnails) == 2
    assert provider._thumbnail_bytes <= provider.max_thumbnail_bytes
    result = provider("2")
    result.fill(QColor("black"))
    assert provider("2").pixelColor(0, 0) == QColor("blue")


@pytest.mark.parametrize("mutation", ["frame", "uuid", "ref", "file_hash", "preview_hash", "ambiguous"])
def test_conflicting_identity_never_uses_current_canvas(tmp_path, mutation, qtbot):
    row = _material(tmp_path, "red", "red")
    feature = _feature(row)
    rows = [row]
    if mutation == "frame":
        feature.properties["geometry_source_frame_ref"] = "red@rev:1"
    elif mutation == "uuid":
        feature.source["source_image_id"] = "unknown"
    elif mutation == "ref":
        feature.properties["geometry_source_ref"] = "other.png"
    elif mutation == "file_hash":
        row["sha256"] = feature.source["source_image_sha256"] = "f" * 64
    elif mutation == "preview_hash":
        row["preview_image_sha256"] = feature.properties["geometry_source_sha256"] = "f" * 64
        feature.geometry.source_revision = "f" * 64
    else:
        rows.append(deepcopy(row))
    provider, _ = _provider(tmp_path, rows, [feature])
    assert _ready(provider, "f", qtbot) is None


def test_reencoded_material_with_other_png_metadata_keeps_its_identity(tmp_path, qtbot):
    row = _material(tmp_path, "red", "red")
    image = QImage(12, 10, QImage.Format.Format_RGBA8888)
    image.fill(QColor("red"))
    image.setDotsPerMeterX(9000)
    image.setText("capture", "re-encoded")
    path = tmp_path / row["path"]
    before = path.read_bytes()
    assert image.save(str(path), "PNG", 100)
    assert path.read_bytes() != before
    row["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    provider, _ = _provider(tmp_path, [row], [_feature(row)])
    assert _ready(provider, "f", qtbot).pixelColor(0, 0) == QColor("red")


def test_changed_or_missing_file_invalidates_decoded_material(tmp_path, qtbot):
    row = _material(tmp_path, "red", "red")
    provider, _ = _provider(tmp_path, [row], [_feature(row)])
    assert _ready(provider, "f", qtbot) is not None
    path = tmp_path / row["path"]
    path.write_bytes(b"changed bytes")
    assert _ready(provider, "f", qtbot) is None
    path.unlink()
    assert _ready(provider, "f", qtbot) is None


def test_geometry_changes_and_pixel_features_use_own_source(tmp_path, qtbot):
    row = _material(tmp_path, "red", "red")
    feature = _feature(row, shape="ellipse")
    pixel = _feature(row, identifier="pixel", kind=FeatureKind.PIXEL)
    provider, _ = _provider(tmp_path, [row], [feature, pixel])
    crop = _ready(provider, "f", qtbot)
    assert crop.pixelColor(0, 0).alpha() == 0
    assert crop.pixelColor(3, 2) == QColor("red")
    assert _ready(provider, "pixel", qtbot).size().toTuple() == (1, 1)
    assert _ready(provider, "pixel", qtbot).pixelColor(0, 0) == QColor("red")
    feature.geometry.bbox = dict(x=1, y=1, w=2, h=2)
    assert _ready(provider, "f", qtbot).size().toTuple() == (2, 2)
    feature.geometry.coordinate_space = "screen_physical_px"
    assert _ready(provider, "f", qtbot) is None


def test_saved_frame_origin_retains_exact_material_binding(tmp_path, qtbot):
    row = _material(tmp_path, "red", "red")
    feature = _feature(row)
    row["source_frame_origin"] = row.pop("source_frame_ref")
    feature.properties["geometry_source_ref"] = row["path"]
    assert subject_source_row(feature, [row]) is row
    provider, _ = _provider(tmp_path, [row], [feature], max_bytes=1)
    assert _ready(provider, "f", qtbot) is None
    assert not provider._sources


@pytest.mark.parametrize("history_first", [False, True])
def test_frame_binding_uses_active_publication_and_material_binding_keeps_origin(tmp_path, qtbot, history_first):
    original = _material(tmp_path, "red", "red")
    saved = deepcopy(original)
    original["source_frame_origin"] = original.pop("source_frame_ref")
    saved.update(id="saved", path="saved.png")
    saved_path = tmp_path / saved["path"]
    image = QImage(str(tmp_path / original["path"]))
    assert image.save(str(saved_path), "PNG", 1)
    saved["sha256"] = hashlib.sha256(saved_path.read_bytes()).hexdigest()
    assert saved["sha256"] != original["sha256"]
    rows = [original, saved] if history_first else [saved, original]

    frame_bound = _feature(original)
    frame_bound.source.clear()
    file_bound = _feature(original, identifier="file-bound")
    assert subject_source_row(frame_bound, rows) is saved
    assert subject_source_row(file_bound, rows) is original
    assert subject_source_row(frame_bound, [original]) is None
    assert subject_source_row(frame_bound, [saved, deepcopy(saved), original]) is None
    provider, _ = _provider(tmp_path, rows, [frame_bound, file_bound])
    assert _ready(provider, frame_bound.id, qtbot).pixelColor(0, 0) == QColor("red")
    assert _ready(provider, file_bound.id, qtbot).pixelColor(0, 0) == QColor("red")

    image.fill(QColor("blue"))
    assert image.save(str(saved_path), "PNG")
    saved["sha256"] = hashlib.sha256(saved_path.read_bytes()).hexdigest()
    assert _ready(provider, frame_bound.id, qtbot) is None
    assert _ready(provider, file_bound.id, qtbot).pixelColor(0, 0) == QColor("red")


@pytest.mark.parametrize("shape,points", [
    ("polygon", [(2, 2), (8, 2), (2, 8)]),
    ("path", [(2, 2), (8, 8)]),
])
def test_non_rectangular_crops_mask_other_pixels(tmp_path, qtbot, shape, points):
    row = _material(tmp_path, "red", "red")
    feature = _feature(row)
    feature.geometry = FeatureGeometry(type=shape, points=points)
    provider, _ = _provider(tmp_path, [row], [feature])
    image = _ready(provider, "f", qtbot)
    assert image is not None
    assert image.pixelColor(0, 0) == QColor("red")
    outside = (5, 0) if shape == "path" else (5, 5)
    assert image.pixelColor(*outside).alpha() == 0


def test_project_path_escape_is_rejected(tmp_path, qtbot):
    row = _material(tmp_path, "red", "red")
    feature = _feature(row)
    row["path"] = feature.source["source_image_ref"] = "../red.png"
    provider, _ = _provider(tmp_path, [row], [feature])
    assert _ready(provider, "f", qtbot) is None


def test_slow_decode_keeps_gui_live_coalesces_and_cancels(tmp_path, monkeypatch, qtbot):
    from threading import Event
    import screen_selector.selector.ui.info_panel.graph_node_thumbnails as module
    started, release = Event(), Event()
    original = module._decode_material
    calls = []
    def slow(path, row):
        calls.append(path.name)
        started.set()
        assert release.wait(5)
        return original(path, row)
    monkeypatch.setattr(module, "_decode_material", slow)
    row = _material(tmp_path, "red", "red")
    first, second = _feature(row), _feature(row, identifier="second")
    provider, _ = _provider(tmp_path, [row], [first, second])
    ready = []
    provider.thumbnail_nodes_ready.connect(ready.extend)
    assert provider("f") is GRAPH_THUMBNAIL_PENDING
    assert provider("second") is GRAPH_THUMBNAIL_PENDING
    heartbeat = []
    timer = QTimer()
    timer.timeout.connect(lambda: heartbeat.append(True))
    timer.start(5)
    try:
        qtbot.waitUntil(lambda: started.is_set() and len(heartbeat) >= 3)
        assert calls == ["red.png"]
        provider.cancel_pending()  # Graph hide/toggle-off cancels UI waiters.
        release.set()
        qtbot.waitUntil(lambda: provider._active is None)
        assert ready == []
        assert provider("second").pixelColor(0, 0) == QColor("red")
    finally:
        release.set()
        timer.stop()


@pytest.mark.parametrize("destroy", [False, True])
def test_document_change_drops_old_decode_and_destroy_has_no_late_callback(tmp_path, monkeypatch, qtbot, destroy):
    from threading import Event
    import screen_selector.selector.ui.info_panel.graph_node_thumbnails as module
    started, release, finished = Event(), Event(), Event()
    original = module._decode_material
    def slow(path, row):
        started.set()
        assert release.wait(5)
        try:
            return original(path, row)
        finally:
            finished.set()
    monkeypatch.setattr(module, "_decode_material", slow)
    row = _material(tmp_path, "red", "red")
    provider, _ = _provider(tmp_path, [row], [_feature(row)])
    ready = []
    provider.thumbnail_nodes_ready.connect(ready.extend)
    assert provider("f") is GRAPH_THUMBNAIL_PENDING
    qtbot.waitUntil(started.is_set)
    provider.invalidate()
    if destroy:
        provider.deleteLater()
        _PROVIDERS.remove(provider)
    qtbot.wait(20)
    release.set()
    qtbot.waitUntil(finished.is_set)
    qtbot.wait(20)
    assert ready == []
    if not destroy:
        assert provider._active is None
        assert not provider._sources


def test_scattered_sources_queue_is_bounded_and_hide_drops_pending_work(tmp_path, monkeypatch, qtbot):
    from threading import Event
    import screen_selector.selector.ui.info_panel.graph_node_thumbnails as module
    release = Event()
    calls = []
    original = module._decode_material
    def slow(path, row):
        calls.append(path.name)
        assert release.wait(5)
        return original(path, row)
    monkeypatch.setattr(module, "_decode_material", slow)
    rows = [_material(tmp_path, f"source-{i}", "red") for i in range(30)]
    features = [_feature(row, identifier=row["id"]) for row in rows]
    provider, _ = _provider(tmp_path, rows, features)
    try:
        for feature in features:
            assert provider(feature.id) is GRAPH_THUMBNAIL_PENDING
        assert len(provider._queue) == 24
        assert len(provider._waiting) == 25
        assert provider._overflow
        provider.cancel_pending()
        release.set()
        qtbot.waitUntil(lambda: provider._active is None)
        assert calls == ["source-0.png"]
        assert not provider._waiting
        assert not provider._queue
        assert not provider._overflow
    finally:
        release.set()


def test_capacity_feedback_waits_for_completion_and_all_visible_sources_progress(tmp_path, monkeypatch, qtbot):
    """Model GraphView's ready -> invalidate pending -> request again feedback."""
    from threading import Event
    import screen_selector.selector.ui.info_panel.graph_node_thumbnails as module
    started, release = Event(), Event()
    calls = []
    original = module._decode_material
    def slow_first(path, row):
        calls.append(path.name)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return original(path, row)
    monkeypatch.setattr(module, "_decode_material", slow_first)
    rows = [_material(tmp_path, f"source-{i}", "red") for i in range(30)]
    features = [_feature(row, identifier=row["id"]) for row in rows]
    provider, _ = _provider(tmp_path, rows, features)
    completed = set()
    notifications = []
    request_count = 0
    def request(node_id):
        nonlocal request_count
        request_count += 1
        image = provider(node_id)
        if image is not GRAPH_THUMBNAIL_PENDING:
            assert image is not None
            completed.add(node_id)
    def retry(node_ids):
        notifications.append(list(node_ids))
        for node_id in node_ids:
            request(node_id)
    provider.thumbnail_nodes_ready.connect(retry)
    capacity_notifications = []
    def retry_pending():
        capacity_notifications.append(True)
        for feature in features:
            if feature.id not in completed:
                request(feature.id)
    provider.pending_retry_requested.connect(retry_pending)
    try:
        for feature in features:
            request(feature.id)
        qtbot.waitUntil(started.is_set)
        qtbot.wait(50)
        assert notifications == []
        assert capacity_notifications == []
        assert request_count == 30
        assert len(provider._queue) == 24
        assert provider._overflow
        release.set()
        qtbot.waitUntil(lambda: len(completed) == 30, timeout=5000)
        assert len(calls) == len(set(calls)) == 30
        assert len(notifications) == 30
        assert 1 <= len(capacity_notifications) <= 30
        assert len(provider._sources) <= 4
        assert not provider._waiting
        assert not provider._queue
        assert not provider._overflow
    finally:
        release.set()


def test_capacity_retry_uses_current_viewport_after_more_than_192_deferred_nodes(tmp_path, monkeypatch, qtbot):
    from threading import Event
    import screen_selector.selector.ui.info_panel.graph_node_thumbnails as module
    started, release = Event(), Event()
    calls = []
    original = module._decode_material
    def slow_first(path, row):
        calls.append(row["id"])
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return original(path, row)
    monkeypatch.setattr(module, "_decode_material", slow_first)
    material = _material(tmp_path, "same-pixels", "red")
    rows = []
    for index in range(230):
        row = deepcopy(material)
        row["id"] = f"source-{index}"
        row["source_frame_ref"]["asset_id"] = row["id"]
        rows.append(row)
    features = [_feature(row, identifier=row["id"]) for row in rows]
    provider, _ = _provider(tmp_path, rows, features)
    # An overlapping old pending node remains visible while the viewport moves.
    # Retaining only the latest 192 deferred IDs used to lose this node forever.
    visible = {"source-26", "source-229"}
    completed = set()
    def request(node_id):
        image = provider(node_id)
        if image is not GRAPH_THUMBNAIL_PENDING:
            assert image is not None
            completed.add(node_id)
    def retry_ready(node_ids):
        for node_id in node_ids:
            if node_id in visible:
                request(node_id)
    def retry_pending():
        for node_id in visible - completed:
            request(node_id)
    provider.thumbnail_nodes_ready.connect(retry_ready)
    provider.pending_retry_requested.connect(retry_pending)
    try:
        for feature in features:
            assert provider(feature.id) is GRAPH_THUMBNAIL_PENDING
        qtbot.waitUntil(started.is_set)
        assert len(provider._queue) == 24
        assert len(provider._waiting) == 25
        assert provider._overflow is True  # No growing deferred-ID collection.
        release.set()
        qtbot.waitUntil(lambda: completed == visible, timeout=5000)
        assert set(calls) == {*(f"source-{i}" for i in range(25)), *visible}
        assert len(calls) == 27
    finally:
        release.set()


def test_new_viewport_replaces_cold_queue_after_only_the_running_source(tmp_path, monkeypatch, qtbot):
    from threading import Event
    import screen_selector.selector.ui.info_panel.graph_node_thumbnails as module
    started, release = Event(), Event()
    calls = []
    original = module._decode_material
    def slow_first(path, row):
        calls.append(row["id"])
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return original(path, row)
    monkeypatch.setattr(module, "_decode_material", slow_first)
    rows = [_material(tmp_path, f"old-{i}", "red") for i in range(30)]
    rows += [_material(tmp_path, "917", "blue"), _material(tmp_path, "neighbor", "green")]
    features = [_feature(row, identifier=row["id"]) for row in rows]
    provider, _ = _provider(tmp_path, rows, features)
    ready = []
    retries = []
    provider.thumbnail_nodes_ready.connect(ready.extend)
    provider.pending_retry_requested.connect(lambda: retries.append(True))
    try:
        for feature in features[:30]:
            assert provider(feature.id) is GRAPH_THUMBNAIL_PENDING
        qtbot.waitUntil(started.is_set)
        assert len(provider._queue) == 24
        assert provider._overflow

        # The UI publishes the latest viewport before sending its visible IDs,
        # ordered with the focused node first. Native active work stays bounded.
        provider.cancel_pending()
        assert provider("917") is GRAPH_THUMBNAIL_PENDING
        assert provider("neighbor") is GRAPH_THUMBNAIL_PENDING
        assert len(provider._queue) == 2
        release.set()
        qtbot.waitUntil(lambda: provider._active is None and not provider._queue)

        assert calls == ["old-0", "917", "neighbor"]
        assert ready == ["917", "neighbor"]
        assert retries == []
        assert provider("917").pixelColor(0, 0) == QColor("blue")
        # Finishing the old in-flight decode still provides reusable verified
        # pixels if the user subsequently navigates back to that source.
        assert provider("old-0").pixelColor(0, 0) == QColor("red")
        assert len(calls) == 3
    finally:
        release.set()
