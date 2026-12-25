"""Synthetic persistence failures never replace the accepted document."""
from copy import deepcopy
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.persistence.autosave_worker import AutoSaveCompletion, AutoSaveResult
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
from screen_selector.selector.persistence.serializers import image_primitive_feature_to_dict
from tests.selector_project_load_support import ProjectLoadTestHost
from tests.test_canvas_object_state_schema import _minimal_project_payload


class _Host(ProjectLoadTestHost):
    def __init__(self):
        self.graph_manager = GraphManager()
        self.elements_map = self.graph_manager.elements
        self.features_map, self.feature_matches_map, self.markup_groups_map = {}, {}, {}
        self.canvas_view = SimpleNamespace(base_pixmap=None)
        self.main_window_logic = SimpleNamespace()
        self.initialize_project_load_host()
        self.current_project_file_path = "A.json"
        self.current_project_name = "A"
        self.data_manager = DataManager(self)
        self.graph_manager.add_element(ScreenElement(0, 0, 10, 10, id="1", name="unsaved A"))
        self.data_manager.elements_data["A-uuid"] = self.elements_map["1"]
        self.data_manager.current_save_diagnostics = {"accepted": "A"}


def _payload():
    payload = _minimal_project_payload()
    payload["canvas_object_state"] = {"hidden_ids": {"element": [], "feature": [], "edge": []},
                                      "locked_objects": [], "last_roi_element_id": None}
    return payload


def _write(tmp_path, payload):
    path = tmp_path / "B.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("bad", ["object", "layer", "feature", "target"])
def test_bad_domain_materialization_preserves_a(tmp_path, bad):
    payload = _payload()
    if bad == "object":
        payload["canvas_object_state"]["hidden_ids"]["element"] = ["missing-B"]
    elif bad == "layer":
        payload["canvas_layer_state"]["layers"][1]["id"] = "base"
    elif bad == "feature":
        payload["image_features"] = [image_primitive_feature_to_dict(ImagePrimitiveFeature(
            id="diff-B", kind=FeatureKind.STATIC_DIFF, name="broken relation",
            authoring_selector_mode="gui_automation", base_feature_id="missing-base",
            compare_feature_id="missing-compare"))]
    else:
        payload["platform_target"] = {"schema_version": 1, "selections": {}, "active": {
            "mode": "industrial", "context": "default", "platform_id": "missing",
            "title": "Missing", "project_consumer": "fixture", "artifact_kind": "fixture",
            "requirements": []}}
    path = _write(tmp_path, payload)
    # Layer and target invariants already belong to reader validation; object
    # references and feature relations fail only during detached materialization.
    assert ProjectPackageReader().read(path).ok == (bad in {"object", "feature"})
    host = _Host()
    dm = host.data_manager
    before = (dm.current_project_id, host._project_generation, dm._autosave_generation,
              host.elements_map["1"], deepcopy(dm.current_save_diagnostics))

    result = dm.load_annotations(path)

    assert not result.committed and result.report["errors"]
    assert (dm.current_project_id, host._project_generation, dm._autosave_generation) == before[:3]
    assert host.elements_map == {"1": before[3]} and dm.elements_data == {"A-uuid": before[3]}
    assert host.current_project_file_path == "A.json"
    assert dm.current_save_diagnostics == before[4]
    assert not dm.project_load_blocked


def test_success_has_receipt_and_failed_postcommit_projection_is_warning(tmp_path, monkeypatch):
    host = _Host()
    dm = host.data_manager
    monkeypatch.setattr(dm, "_apply_timeline_selection_snapshot", Mock(side_effect=RuntimeError("UI observer")))
    result = dm.load_annotations(_write(tmp_path, _payload()))
    assert result.committed and result.receipt.project_generation == 1
    assert dm.current_load_result is result
    assert not host.elements_map and host.current_project_file_path.endswith("B.json")
    assert host._project_load_checkpoint is None
    assert any(item.get("projection") == "timeline_selection" for item in result.report["warnings"])


def test_origin_change_during_prepare_rejects_without_replacing_edit(tmp_path, monkeypatch):
    from screen_selector.selector.persistence import project_load_transaction as owner
    host = _Host()
    prepare = owner.prepare_project_load

    def changed(*args, **kwargs):
        result = prepare(*args, **kwargs)
        host.elements_map["1"].name = "newer A edit"
        return result

    monkeypatch.setattr(owner, "prepare_project_load", changed)
    result = host.data_manager.load_annotations(_write(tmp_path, _payload()))
    assert not result.committed
    assert host.elements_map["1"].name == "newer A edit"
    assert host._project_generation == 0 and not host.data_manager.project_load_blocked


def test_pending_focus_autosave_resumes_after_rolled_back_apply(tmp_path, monkeypatch):
    host = _Host()
    dm = host.data_manager
    schedule = SimpleNamespace(pending=True, cancel=Mock())
    dm._focus_autosave_schedule = schedule
    monkeypatch.setattr(host, "apply_prepared_project_load", Mock(side_effect=RuntimeError("apply")))
    resume = Mock()
    monkeypatch.setattr(dm, "trigger_auto_save", resume)
    result = dm.load_annotations(_write(tmp_path, _payload()))
    assert not result.committed and host.elements_map["1"].name == "unsaved A"
    schedule.cancel.assert_called_once()
    resume.assert_called_once()


@pytest.mark.parametrize("committed", [False, True])
def test_requested_autosave_resumes_after_the_load(tmp_path, monkeypatch, committed):
    host = _Host()
    dm = host.data_manager
    # Requested before the load; its worker has not started yet.
    dm._autosave_rerun_requested = True
    assert dm.autosave_in_progress and not dm._autosave_running
    if not committed:
        monkeypatch.setattr(host, "apply_prepared_project_load", Mock(side_effect=RuntimeError("apply")))
    resume = Mock()
    monkeypatch.setattr(dm, "trigger_auto_save", resume)
    result = dm.load_annotations(_write(tmp_path, _payload()))
    assert result.committed is committed
    resume.assert_called_once()


def test_stale_autosave_completion_does_not_touch_replacement(qapp):
    host = _Host()
    dm = host.data_manager
    result = AutoSaveResult(ok=True)
    result.ready.set()
    completion = AutoSaveCompletion(dm, "A-autosave.json", result, generation=dm._autosave_generation)
    dm._autosave_completion = completion
    finished = Mock()
    dm._on_autosave_finished = finished
    dm._autosave_generation += 1
    dm.current_project_id = "replacement-B"
    dm._autosave_running = True
    completion._poll()
    finished.assert_not_called()
    # The retired worker reports nothing, yet stops blocking the next autosave.
    assert not dm._autosave_running and dm._autosave_completion is None


def test_save_requested_behind_a_superseded_worker_starts_for_the_replacement(qapp, tmp_path):
    host = _Host()
    dm = host.data_manager
    dm.auto_save_base_dir = str(tmp_path)
    result = AutoSaveResult(ok=True)
    completion = AutoSaveCompletion(dm, "A-autosave.json", result, generation=dm._autosave_generation)
    dm._autosave_completion = completion
    dm._autosave_running = True
    dm.reset_for_new_project()  # A's worker is still writing
    resume = Mock()
    dm._on_autosave_finished = Mock()
    dm.trigger_auto_save()  # the fresh project asks for its own save: queued behind A
    assert dm._autosave_rerun_requested and dm.autosave_in_progress
    dm.trigger_auto_save = resume
    result.ready.set()
    completion._poll()
    dm._on_autosave_finished.assert_not_called()
    resume.assert_called_once()
    assert not dm.autosave_in_progress


def test_applying_blocks_direct_save_snapshot_but_queues_autosave():
    host = _Host()
    dm = host.data_manager
    dm._project_load_applying = True
    for call in (lambda: dm.save_annotations("unwritten.json"), dm.capture_auto_save_snapshot,
                 lambda: dm.save_annotations_from_snapshot(None, "unwritten.json"), dm.save_auto_save_now):
        with pytest.raises(RuntimeError, match="project_load_applying"):
            call()
    dm.trigger_auto_save()
    assert dm._autosave_rerun_requested


def test_region_payload_validation_precedes_cache_mutation():
    from screen_selector.cv.segmentation import models
    region_id, path = "load-transaction-fixture", "fixture-region.png"
    pixels = np.zeros((2, 3, 4), dtype=np.uint8)
    try:
        models.register_region_payload_with_id(pixels, region_id, path)
        region = models.get_region_by_id(region_id)
        view = models.find_view_by_image_path(path)
        pixels[:] = 255
        assert not region.rgba.any()
        with pytest.raises(ValueError):
            models.register_region_payload_with_id(np.zeros((2, 3, 3), dtype=np.uint8), region_id, path)
        assert models.get_region_by_id(region_id) is region
        assert models.find_view_by_image_path(path) is view and not region.rgba.any()
    finally:
        models.unregister_region(region_id)


@pytest.mark.parametrize("entry_kind", ["canonical", "descriptor"])
def test_relative_load_preserves_absolute_identity_image_and_region_refs(qapp, tmp_path, monkeypatch, entry_kind):
    from PySide6.QtGui import QColor, QImage
    from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
    from screen_selector.cv.segmentation import models
    from screen_selector.selector.domain.models import ImageAnnotationEntry
    from screen_selector.selector.persistence.result_project_adapter import (
        declared_result_source_files, paths_for_result_project, prepare_source_project, rebuild_result_project,
    )
    from tests.test_selector_cv_metadata_persistence import _DummyCanvasController, _canonical_source_element

    paths = paths_for_result_project(tmp_path / "workspace", "relative")
    prepare_source_project(paths, language_code="ru_RU")
    region_id = "relative-load-fixture"
    region_path = paths.source_root / "region-input.png"
    image = QImage(4, 4, QImage.Format.Format_RGBA8888)
    image.fill(QColor(12, 34, 56, 255))
    assert image.save(str(region_path))
    entry = ImageAnnotationEntry(image_path=str(region_path), annotation="relative region", region_id=region_id)
    element = _canonical_source_element(x1=0, y1=0, x2=4, y2=4, id="1", name="Relative", image_series=[entry])
    canvas = _DummyCanvasController({"1": element})
    canvas.canvas_view.base_pixmap = image
    assert DataManager(canvas).save_annotations(str(paths.source_project_path))
    before = json.loads(paths.source_project_path.read_bytes())["gui_elements"][0]["image_series"][0]["assets"]
    if entry_kind == "descriptor":
        assert not rebuild_result_project(
            paths, source_files=declared_result_source_files(paths), language_code="ru_RU",
        ).conflicts
    entry_path = paths.result_project_path if entry_kind == "descriptor" else paths.source_project_path
    monkeypatch.chdir(tmp_path)
    relative = os.path.relpath(entry_path, tmp_path)
    loader = DataManager(_DummyCanvasController())
    try:
        result = loader.load_annotations(relative)
        assert result.committed, result.report
        assert result.receipt.entry_path == str(entry_path)
        assert result.receipt.canonical_path == str(paths.source_project_path)
        assert loader.current_project_dir == str(paths.source_root)
        assert loader.canvas_controller.base_pixmap.size() == image.size()
        loaded = next(iter(loader.graph_manager.elements.values())).image_series[0]
        np.testing.assert_array_equal(ImageArtifactReader().rgba(loaded.image_path),
                                      np.tile([12, 34, 56, 255], (4, 4, 1)).astype(np.uint8))
        assert loaded.assets == before
        empty = ProjectPackageReader().read("")
        assert not empty.ok and "empty" in empty.error_detail
    finally:
        models.unregister_region(region_id)
