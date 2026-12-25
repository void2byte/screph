from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage
import numpy as np
import pytest

from screen_selector.cv.frame_trials.store import FrameTrialStore, FrameTrialStoreError
from screen_selector.cv.frame_trials.result_codec import ResultCodec, decode_result, encode_result
from screen_selector.cv.methods.core.types import CVFrame, CVIssue, CVResultStatus
from screen_selector.cv.programmable.values import CVValuePayload


def preview(color="red"):
    image = QImage(12, 9, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    return image


def full_result():
    image = np.arange(36, dtype=np.uint8).reshape(3, 4, 3)
    frame = CVFrame(image=image, base_image=image, mask=np.ones((3, 4), np.uint8),
                    contours=[np.array([[[0, 1]], [[2, 3]]], dtype=np.int32)],
                    values=CVValuePayload({"null": None, "false": False, "zero": 0,
                                           "scores": np.array([0.2, 0.5], dtype=np.float32)}),
                    preview_qimg=preview(), text="typed result", status=CVResultStatus.OK,
                    issues=(CVIssue("example issue", code="example"),),
                    artifacts={"reserved": {"$type": "untrusted_user_mapping", "value": 0}})
    trace = ({"id": "step1", "output_payloads": {"image": image}, "frame": frame,
              "preview": preview("blue"), "values": CVValuePayload(False)},)
    return SimpleNamespace(frame=frame, pipeline_trace=trace, execution_recipe_hash="sha256:" + "1" * 64,
                           request=SimpleNamespace(mode="Pipeline", ui_mode="pipeline_linear", image=image))


@pytest.fixture
def store(tmp_path):
    owner = FrameTrialStore(tmp_path / "trials")
    yield owner
    owner.close()


def test_trial_snapshot_order_and_nonvisual_outputs(store):
    metadata = {"recipe": {"mode": "linear", "steps": ["threshold"]}, "frame_indices": [7, 2]}
    run = store.create_run(metadata)
    metadata["recipe"]["steps"].append("mutated")
    source = {"identity": "video", "revision": "frozen", "frame_index": 7}
    store.write_frame(run, 7, image=preview(), text="mask", source=source, elapsed_ms=2.5)
    source["revision"] = "mutated"
    store.write_frame(run, 2, image=None, text="zero targets", status="completed")
    store.write_frame(run, 8, image=None, status="failed", error="runtime unavailable")
    manifest = store.finish_run(run, "completed")
    assert manifest["saved"] is False
    assert [frame["frame_index"] for frame in manifest["frames"]] == [2, 7, 8]
    assert manifest["metadata"]["recipe"]["steps"] == ["threshold"]
    assert manifest["frames"][1]["source"]["revision"] == "frozen"
    assert store.read_image(run, 2) is None
    assert store.read_image(run, 8) is None
    assert store.read_image(run, 7).pixelColor(0, 0) == QColor("red")
    assert store.read_run(run)["frames"][2]["error"] == "runtime unavailable"


def test_explicit_save_reopens_and_transient_clear_preserves_saved(tmp_path):
    root = tmp_path / "trials"
    unrelated = tmp_path / "ordinary_cv_result"
    unrelated.write_text("existing CV result")
    first = FrameTrialStore(root)
    run = first.create_run({"mode": "graph"})
    first.write_frame(run, 3, image=preview("blue"), text="output")
    with pytest.raises(FrameTrialStoreError, match="Finish"):
        first.save_run(run)
    first.finish_run(run, "cancelled")
    assert first.save_run(run) == run
    assert first.save_run(run) == run
    first.clear_run(run)
    assert first.read_run(run)["saved"] is True
    with pytest.raises(FrameTrialStoreError, match="writable"):
        first.write_frame(run, 3, image=preview())
    with pytest.raises(FrameTrialStoreError, match="immutable"):
        first.finish_run(run, "completed")
    first.close()
    second = FrameTrialStore(root)
    try:
        assert [item["run_id"] for item in second.list_saved()] == [run]
        assert second.read_run(run)["state"] == "cancelled"
        assert second.read_image(run, 3).pixelColor(0, 0) == QColor("blue")
        assert unrelated.read_text() == "existing CV result"
    finally:
        second.close()


def test_close_removes_unsaved_and_is_idempotent(store):
    run = store.create_run({})
    session = store._session
    store.write_frame(run, 0, image=preview())
    store.close()
    store.close()
    assert not session.exists()
    with pytest.raises(FrameTrialStoreError, match="closed"):
        store.read_run(run)


def test_startup_preserves_another_live_session(store):
    run = store.create_run({})
    store.write_frame(run, 1, image=preview())
    other = FrameTrialStore(store.root)
    try:
        assert store._session.exists()
        assert store.read_image(run, 1).pixelColor(0, 0) == QColor("red")
        with pytest.raises(FrameTrialStoreError, match="does not exist"):
            other.read_run(run)
        other.close()
        assert store._session.exists()
    finally:
        other.close()


def test_startup_removes_crashed_session_but_preserves_saved(tmp_path):
    root = tmp_path / "trials"
    code = (
        "from pathlib import Path; import os; "
        "from screen_selector.cv.frame_trials.store import FrameTrialStore; "
        "s = FrameTrialStore(Path(os.environ['TRIAL_TEST_ROOT'])); "
        "a = s.create_run({'label': 'saved'}); s.finish_run(a, 'completed'); s.save_run(a); "
        "s.create_run({'label': 'abandoned'}); os._exit(0)"
    )
    import os
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], env={**os.environ, "TRIAL_TEST_ROOT": str(root)}, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    old_session = next((root / "temporary").iterdir())
    owner = FrameTrialStore(root)
    try:
        assert not old_session.exists()
        assert len(owner.list_saved()) == 1
        assert owner.list_saved()[0]["metadata"]["label"] == "saved"
    finally:
        owner.close()


def test_concurrent_frame_writes_publish_complete_ordered_manifest(store):
    run = store.create_run({"frames": list(range(12))})
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(store.write_frame, run, index, image=preview(), text=str(index)) for index in reversed(range(12))]
        for future in futures:
            future.result()
    assert [frame["frame_index"] for frame in store.read_run(run)["frames"]] == list(range(12))


def test_failed_manifest_publication_preserves_previous_preview(store, monkeypatch):
    run = store.create_run({})
    store.write_frame(run, 1, image=preview(), text="original")
    directory = store._run_directory(run)
    before = set(directory.iterdir())
    original = store._atomic_write

    def fail_manifest(path, data):
        if path.name == "manifest.json":
            raise OSError("simulated interrupted publication")
        return original(path, data)

    monkeypatch.setattr(store, "_atomic_write", fail_manifest)
    with pytest.raises(OSError, match="interrupted"):
        store.write_frame(run, 1, image=preview("green"), text="replacement")
    assert store.read_run(run)["frames"][0]["text"] == "original"
    assert store.read_image(run, 1).pixelColor(0, 0) == QColor("red")
    assert set(directory.iterdir()) == before


def test_failed_save_does_not_publish_or_damage_transient(store, monkeypatch):
    run = store.create_run({})
    store.write_frame(run, 0, image=preview())
    store.finish_run(run, "completed")

    def fail_copy(*args):
        raise OSError("disk failure")

    monkeypatch.setattr("screen_selector.cv.frame_trials.store.shutil.copyfile", fail_copy)
    with pytest.raises(OSError, match="disk failure"):
        store.save_run(run)
    assert store.list_saved() == []
    assert store.read_run(run)["saved"] is False
    assert not list(store._session.glob("save_*"))


@pytest.mark.parametrize("corruption", ["manifest", "image", "missing_image", "dimensions", "path"])
def test_saved_corruption_is_rejected_without_cleanup(store, corruption):
    run = store.create_run({})
    store.write_frame(run, 0, image=preview())
    store.finish_run(run, "completed")
    store.save_run(run)
    directory = store._saved / run
    path = directory / "manifest.json"
    envelope = json.loads(path.read_bytes())
    artifact = envelope["payload"]["frames"][0]["image"]
    if corruption == "manifest":
        envelope["payload"]["metadata"]["injected"] = True
    elif corruption == "image":
        image_path = directory / artifact["file"]
        data = image_path.read_bytes()
        image_path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    elif corruption == "missing_image":
        (directory / artifact["file"]).unlink()
    else:
        if corruption == "dimensions":
            artifact["width"] += 1
        else:
            artifact["file"] = "../external.png"
        encoded = store._json_bytes(envelope["payload"], store.MAX_MANIFEST_BYTES)
        envelope["sha256"] = sha256(encoded).hexdigest()
    path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(FrameTrialStoreError):
        store.read_run(run)
    if corruption in {"manifest", "path"}:
        with pytest.raises(FrameTrialStoreError):
            store.inspect_run(run)
        with pytest.raises(FrameTrialStoreError):
            store.list_saved()
    else:
        # A manifest projection makes no claim about preview byte integrity.
        assert store.inspect_run(run)["run_id"] == run
        assert store.list_saved()[0]["run_id"] == run
    store.clear_run(run)
    assert directory.exists()


def test_inspect_and_saved_list_do_not_read_preview_bytes(store, monkeypatch):
    run = store.create_run({"indices": [0, 1]})
    for index in (0, 1):
        store.write_frame(run, index, image=preview())
    store.finish_run(run, "completed")
    store.save_run(run)

    def fail_artifact_read(*args):
        raise AssertionError("Unexpected preview decoding")

    monkeypatch.setattr(store, "_read_artifact", fail_artifact_read)
    assert len(store.inspect_run(run)["frames"]) == 2
    assert store.list_saved()[0]["metadata"]["indices"] == [0, 1]
    with pytest.raises(AssertionError, match="preview decoding"):
        store.read_run(run)
    with pytest.raises(AssertionError, match="preview decoding"):
        store.read_image(run, 0)


def test_limits_fail_without_eviction_or_manifest_change(store, monkeypatch):
    run = store.create_run({})
    store.write_frame(run, 0, image=preview(), text="first")
    original = store.read_run(run)
    monkeypatch.setattr(store, "MAX_FRAMES", 1)
    with pytest.raises(FrameTrialStoreError, match="frame count"):
        store.write_frame(run, 1, image=None)
    monkeypatch.setattr(store, "MAX_RUN_BYTES", 1)
    with pytest.raises(FrameTrialStoreError, match="disk limit"):
        store.write_frame(run, 0, image=preview("green"))
    assert store.read_run(run) == original
    monkeypatch.setattr(store, "MAX_STORE_BYTES", 1)
    with pytest.raises(FrameTrialStoreError, match="disk limit"):
        store.create_run({})
    assert len(list((store._session / "runs").iterdir())) == 1


def test_bounded_json_and_decode_inputs_are_rejected(store, monkeypatch):
    with pytest.raises(FrameTrialStoreError, match="plain JSON"):
        store.create_run({"arbitrary": object()})
    with pytest.raises(FrameTrialStoreError, match="Invalid trial JSON"):
        store.create_run({"number": float("nan")})
    monkeypatch.setattr(store, "MAX_METADATA_BYTES", 16)
    with pytest.raises(FrameTrialStoreError, match="byte limit"):
        store.create_run({"too_long": "x" * 20})
    run = store.create_run({})
    monkeypatch.setattr(store, "MAX_IMAGE_PIXELS", 5)
    with pytest.raises(FrameTrialStoreError, match="dimensions"):
        store.write_frame(run, 0, image=preview())
    assert store.read_run(run)["frames"] == []
    for invalid in ("../outside", "", "a" * 31):
        with pytest.raises(FrameTrialStoreError, match="identity"):
            store.clear_run(invalid)


def test_full_result_and_trace_are_detached_and_survive_save_restart(tmp_path):
    owner = FrameTrialStore(tmp_path / "trials")
    run = owner.create_run({"indices": [2]})
    result = full_result()
    owner.write_frame(run, 2, image=result.frame.preview_qimg, result=result)
    result.frame.image.fill(255)
    detached = owner.read_result(run, 2)
    assert detached.recipe_hash == result.execution_recipe_hash
    assert detached.mode == "Pipeline"
    assert detached.ui_mode == "pipeline_linear"
    assert detached.frame.image[0, 0, 0] == 0
    assert detached.frame.image.flags.writeable is False
    assert detached.input_image[0, 0, 0] == 0
    assert detached.input_image.flags.writeable is False
    assert detached.frame.normalized_status() == CVResultStatus.OK
    assert detached.frame.normalized_issues()[0].code == "example"
    assert detached.frame.values.value["null"] is None
    assert detached.frame.values.value["false"] is False
    assert detached.frame.values.value["zero"] == 0
    np.testing.assert_equal(detached.frame.values.value["scores"], [np.float32(.2), np.float32(.5)])
    assert detached.frame.artifacts["reserved"]["$type"] == "untrusted_user_mapping"
    assert detached.pipeline_trace[0]["values"].value is False
    assert isinstance(detached.pipeline_trace[0]["frame"], CVFrame)
    assert detached.pipeline_trace[0]["preview"].pixelColor(0, 0) == QColor("blue")
    owner.finish_run(run, "completed")
    owner.save_run(run)
    owner.close()
    restored = FrameTrialStore(tmp_path / "trials")
    try:
        assert restored.read_result(run, 2).frame.image[0, 0, 0] == 0
        assert restored.read_result(run, 2).input_image[0, 0, 0] == 0
        assert restored.read_run(run)["frames"][0]["result"] is not None
        assert restored.read_image(run, 2).pixelColor(0, 0) == QColor("red")
    finally:
        restored.close()


def test_failed_full_result_publication_preserves_previous_generation(store, monkeypatch):
    run = store.create_run({})
    store.write_frame(run, 0, image=None, result=full_result())
    before = store.inspect_run(run)
    directory = store._run_directory(run)
    before_files = set(directory.iterdir())
    atomic_write = store._atomic_write
    def fail_manifest(path, data):
        if path.name == "manifest.json":
            raise OSError("publication failed")
        return atomic_write(path, data)
    monkeypatch.setattr(store, "_atomic_write", fail_manifest)
    with pytest.raises(OSError, match="publication failed"):
        store.write_frame(run, 0, image=None, result=full_result())
    assert store.inspect_run(run) == before
    assert set(directory.iterdir()) == before_files
    assert store.read_result(run, 0).frame.text == "typed result"


def test_full_result_asset_corruption_blocks_read_and_save(store):
    run = store.create_run({})
    store.write_frame(run, 0, image=None, result=full_result())
    store.finish_run(run, "completed")
    descriptor = store.inspect_run(run)["frames"][0]["result"]
    asset = next(asset for asset in descriptor["assets"] if asset["bytes"] > 0)
    path = store._run_directory(run) / asset["file"]
    data = path.read_bytes()
    path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    assert store.inspect_run(run)["frames"][0]["result"] == descriptor
    with pytest.raises(FrameTrialStoreError, match="digest"):
        store.read_result(run, 0)
    with pytest.raises(FrameTrialStoreError, match="digest"):
        store.read_run(run)
    with pytest.raises(FrameTrialStoreError, match="digest"):
        store.save_run(run)
    assert store.list_saved() == []


def test_full_result_replacement_removes_only_old_generation(store):
    run = store.create_run({})
    first = store.write_frame(run, 0, image=None, result=full_result())
    directory = store._run_directory(run)
    old_files = [directory / artifact["file"] for artifact in store._result_files(first["result"])]
    store.write_frame(run, 1, image=None, result=full_result())
    store.write_frame(run, 0, image=None, text="text only")
    assert all(not path.exists() for path in old_files)
    assert store.read_result(run, 0) is None
    assert store.read_result(run, 1).frame.text == "typed result"


def test_full_result_codec_rejects_unsafe_or_oversized_descriptors(monkeypatch):
    codec = ResultCodec()
    with pytest.raises(ValueError, match="Unsafe"):
        codec.encode(np.array([object()], dtype=object))
    with pytest.raises(ValueError, match="Unsupported"):
        codec.encode(object())
    data = bytes(1)
    digest = sha256(data).hexdigest()
    with pytest.raises(ValueError, match="Unsafe"):
        ResultCodec({digest: data}).decode({"$type": "array", "asset": digest, "dtype": "O", "shape": [1]})
    with pytest.raises(ValueError, match="budget"):
        ResultCodec({digest: data}).decode({"$type": "array", "asset": digest, "dtype": "u1", "shape": [2**30]})
    with pytest.raises(ValueError, match="Unknown"):
        ResultCodec().decode({"$type": "python", "callable": "execute"})
    document, assets = encode_result(full_result())
    extra = b"unused"
    with pytest.raises(ValueError, match="Unreferenced"):
        decode_result(document, {**assets, sha256(extra).hexdigest(): extra})
    monkeypatch.setattr("screen_selector.cv.frame_trials.result_codec.MAX_RESULT_BYTES", 4)
    with pytest.raises(ValueError, match="oversized"):
        encode_result(full_result())


@pytest.mark.parametrize("value", [None, False, 0])
def test_full_result_preserves_explicit_scalar_presence(store, value):
    run = store.create_run({})
    result = full_result()
    result.frame.values = CVValuePayload(value)
    store.write_frame(run, 0, image=None, result=result)
    restored = store.read_result(run, 0).frame.values
    assert isinstance(restored, CVValuePayload)
    assert restored.value is value


def test_invalid_full_frame_status_is_not_published(store):
    run = store.create_run({})
    result = full_result()
    result.frame.status = "unknown_status"
    with pytest.raises(ValueError, match="Unknown.*status"):
        store.write_frame(run, 0, image=None, result=result)
    assert store.inspect_run(run)["frames"] == []


def test_full_result_png_high_bit_depth_decode_is_bounded():
    image = QImage(2, 2, QImage.Format.Format_RGBA64)
    image.fill(QColor("blue"))
    writer = ResultCodec()
    encoded = writer.encode(image)
    restored = ResultCodec(writer.assets).decode(encoded)
    assert restored.pixelColor(0, 0) == QColor("blue")
