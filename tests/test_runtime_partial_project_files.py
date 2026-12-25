"""Runtime follows the chosen files without rewriting or cloning the project."""

import hashlib
import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from automation_runtime import evaluate_project_cv, load_project_elements
from automation_runtime.project_cv import prepare_project_cv
from screen_selector.cv.reference_assets import PREFIX, PIXELS_KEY, artifact_ref
from tests.test_automation_project_cv import _project


class _FileView:
    def __init__(self, canonical_path, refs):
        self.canonical_path = canonical_path
        self.refs = refs
        self.requested = []

    def resolve_project_ref(self, ref):
        self.requested.append(ref)
        if ref not in self.refs:
            raise ValueError("project reference was not delivered")
        return self.refs[ref]


def _source(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    canonical = _project(root)
    output = io.BytesIO()
    Image.new("RGB", (10, 10), (20, 30, 40)).save(output, format="PNG")
    data = output.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    uri = PREFIX + digest
    ref = "runtime_cv_artifacts/" + artifact_ref(uri)
    image = root / ref
    image.parent.mkdir(parents=True)
    image.write_bytes(data)
    document = json.loads(canonical.read_bytes())
    document["capture_context"] = {
        "raw_size_px": {"w": 100, "h": 80},
        "capture_target": {"kind": "region", "coordinate_space": "screen_physical_px",
                           "rect": {"x": 0, "y": 0, "w": 100, "h": 80}},
    }
    element = document["gui_elements"][0]
    element["display_id"] = "Area"
    element["properties"]["cv_compute_binding"].update(
        mode="Template-Match", params={"template_path": uri})
    element["image_series"] = [{"image_path": ref, "sha256": digest,
                                 "size_px": {"w": 10, "h": 10}, "is_primary": True}]
    canonical.write_text(json.dumps(document), encoding="utf-8")
    return canonical, image, ref, uri


@pytest.mark.parametrize("copied", ["images", "project_document"])
def test_cv_and_gui_templates_follow_partial_file_view(tmp_path, monkeypatch, copied):
    original, original_image, ref, uri = _source(tmp_path)
    delivery = tmp_path / "delivery"
    delivery.mkdir()
    original_bytes = original.read_bytes()
    if copied == "images":
        selected_project = original
        selected_image = delivery / "image.png"
        selected_image.write_bytes(original_image.read_bytes())
        # An incorrect runtime fallback now sees invalid bytes, not the copy.
        original_image.write_bytes(b"original edited after copying")
    else:
        selected_project = delivery / "canonical.json"
        selected_project.write_bytes(original_bytes)
        selected_image = original_image
        modified = json.loads(original_bytes)
        modified["gui_elements"][0]["bounding_box"]["width"] = 31
        original.write_text(json.dumps(modified), encoding="utf-8")
    view = _FileView(selected_project, {ref: selected_image})

    def run(**kwargs):
        from screen_selector.cv.methods.core.types import CVFrame
        assert kwargs["params"][PIXELS_KEY][uri][0, 0].tolist() == [40, 30, 20]
        return CVFrame.from_roi_image(kwargs["roi_img"])

    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame", run)
    result = evaluate_project_cv(selected_project, "area-1", np.zeros((80, 100, 3), dtype=np.uint8),
                                 project_files=view)
    elements = load_project_elements(selected_project, project_files=view)
    assert result.project_path == str(selected_project)
    assert elements[0].image_path == str(selected_image)
    assert elements[0].source_bounding_box["width"] == 30
    assert elements[0].template_assets[0].resolved_path == selected_image
    assert set(view.requested) == {ref}
    assert selected_project.read_bytes() == original_bytes
    assert sorted(path.name for path in delivery.iterdir()) == [
        "image.png" if copied == "images" else "canonical.json"]


def test_missing_file_view_reference_never_falls_back_to_original(tmp_path):
    original, _image, _ref, _uri = _source(tmp_path)
    view = _FileView(original, {})
    with pytest.raises(ValueError, match="not delivered"):
        prepare_project_cv(original, project_files=view)
    with pytest.raises(ValueError, match="not delivered"):
        load_project_elements(original, project_files=view)


def test_file_view_for_another_canonical_is_rejected(tmp_path):
    original, image, ref, _uri = _source(tmp_path)
    other = tmp_path / "other.json"
    other.write_bytes(original.read_bytes())
    view = _FileView(other, {ref: image})
    with pytest.raises(ValueError, match="canonical_mismatch"):
        prepare_project_cv(original, project_files=view)
    with pytest.raises(ValueError, match="canonical_mismatch"):
        load_project_elements(original, project_files=view)


def test_partial_image_view_uses_selected_source_and_alpha_dependencies(tmp_path):
    import cv2
    from project_core.storage import ArtifactStore
    from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
    from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter, encode_png, expand_image_refs
    from tests.test_cv_image_artifacts import _crop

    canonical, _image, _ref, _uri = _source(tmp_path)
    store = ArtifactStore(canonical.parent / "runtime_cv_artifacts")
    writer = ImageArtifactWriter(store, producer="partial-view-test")
    pixels = np.random.default_rng(123).integers(0, 256, (240, 320, 4), dtype=np.uint8)
    pixels[:, :, 3] = 255
    source = writer.raster(encode_png(pixels))
    derived, expected = _crop((store, writer, source, pixels), alpha=True)
    refs = expand_image_refs(store, {derived.artifact_ref})
    delivery = tmp_path / "copied-images"
    delivery.mkdir()
    mapping = {}
    for index, ref in enumerate(sorted(refs)):
        # Physical placement/filename is independent of the canonical identity.
        target = delivery / (str(index) + Path(ref).suffix)
        target.write_bytes(store.read_bytes(ref))
        mapping["runtime_cv_artifacts/" + ref] = target
    logical_ref = "runtime_cv_artifacts/" + derived.artifact_ref
    selected = mapping[logical_ref]
    view = _FileView(canonical, mapping)
    reader = ImageArtifactReader()
    decoded = reader.read(selected, verify=True, project_files=view, project_ref=logical_ref)
    np.testing.assert_array_equal(cv2.cvtColor(decoded, cv2.COLOR_BGRA2RGBA), expected)
    assert set(view.requested) == set(mapping)

    project = json.loads(canonical.read_bytes())
    project["gui_elements"][0]["image_series"] = [{
        "image_path": logical_ref, "sha256": hashlib.sha256(selected.read_bytes()).hexdigest(),
        "size_px": {"w": 180, "h": 150}, "is_primary": True,
    }]
    canonical.write_text(json.dumps(project), encoding="utf-8")
    assert load_project_elements(canonical, project_files=view)[0].image_path == str(selected)

    # The original dependency still exists. Omitting its mapping must fail.
    del mapping["runtime_cv_artifacts/" + source.artifact_ref]
    with pytest.raises(ValueError, match="not delivered"):
        reader.read(selected, verify=True, project_files=view, project_ref=logical_ref)
