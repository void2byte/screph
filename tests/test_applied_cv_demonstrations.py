"""Photographic lessons must pass independent object and patch checks on real assets."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from tests.demo_photos import load_photo
from application_test_lab.applied_cv_demo.content import DEMONSTRATIONS
from application_test_lab.applied_cv_demo.evidence import verify_photo
from application_test_lab.applied_cv_demo.photo_contracts import photo_contract
from vision.cv_algorithms.frame_operations import adaptive_threshold, hsv_mask
from vision.cv_algorithms.shapes import detect_hough_circles


@pytest.mark.parametrize("key", ("coins", "color", "document"))
def test_photographic_source_integrity_and_manual_contract(key):
    asset = load_photo(key)
    contract = photo_contract(asset)
    assert len(asset.path.read_bytes()) == asset.provenance["size_bytes"]
    assert sha256(asset.path.read_bytes()).hexdigest() == contract.sha256
    assert asset.provenance["kind"] == "generated_photograph"
    assert asset.provenance["article_urls"]


@pytest.mark.parametrize("key,algorithm", (("coins", detect_hough_circles),
                                          ("color", hsv_mask), ("document", adaptive_threshold)))
def test_authored_change_improves_actual_photographic_result(key, algorithm):
    asset = load_photo(key)
    contract = photo_contract(asset)
    image = cv2.imread(str(asset.path))
    x,y,w,h = contract.roi
    roi = image[y:y+h, x:x+w]
    def run(params):
        if key == "coins":
            mask, metrics = algorithm(roi, **params)
            return mask, metrics
        result = algorithm(roi, params)
        return result["mask"], result["metrics"]
    initial, _ = run(contract.initial_params)
    adjusted = dict(contract.initial_params, **{contract.changed_parameter:contract.changed_value})
    final, metrics = run(adjusted)
    result = verify_photo(final, contract, final=True, previous=initial, metrics=metrics)
    assert result["changed_pixels"] > 0
    if key == "coins":
        assert result["circle_count"] == result["manually_visible_coins"] == 12


def test_coin_count_alone_cannot_pass_wrong_geometry():
    contract = photo_contract(load_photo("coins"))
    mask = np.zeros((contract.roi[3],contract.roi[2]), np.uint8)
    for index in range(12):
        cv2.circle(mask, (30+(index%4)*220,30+(index//4)*220), 20, 255, 1)
    with pytest.raises(AssertionError, match="границей отдельной монеты"):
        verify_photo(mask, contract, final=True, metrics={"circles":12})


@pytest.mark.parametrize("roi", ((249,19,1000,971),(251,21,998,968),(248,18,1004,974),(250,19,1000,970)))
def test_coin_adjustment_survives_source_pixel_rounding_of_real_gesture(roi):
    asset = load_photo("coins")
    contract = replace(photo_contract(asset),roi=roi)
    x,y,w,h = roi
    image = cv2.imread(str(asset.path))[y:y+h,x:x+w]
    initial,first = detect_hough_circles(image,**contract.initial_params)
    final,metrics = detect_hough_circles(image,**{
        **contract.initial_params,contract.changed_parameter:contract.changed_value})
    assert first["circles"] > metrics["circles"] == 12
    verify_photo(final,contract,final=True,previous=initial,metrics=metrics)


def test_initial_coin_result_reports_clipped_border_without_qualifying_it():
    asset = load_photo("coins")
    contract = replace(photo_contract(asset), roi=(250,19,1000,970))
    x,y,w,h = contract.roi
    image = cv2.imread(str(asset.path))[y:y+h,x:x+w]
    mask, metrics = detect_hough_circles(image, **contract.initial_params)
    result = verify_photo(mask, contract, final=False, metrics=metrics)
    assert result["clipped_border_contours"] == [[0,0,4,6]]
    assert not result["circle_geometry_verified"]
    with pytest.raises(AssertionError, match="не имеет площади"):
        verify_photo(mask, contract, final=True, metrics=metrics)
    malformed = np.zeros_like(mask)
    malformed[20,20] = 255
    with pytest.raises(AssertionError, match="не имеет площади"):
        verify_photo(malformed, contract, final=False)


def test_photo_contract_rejects_changed_asset():
    asset = load_photo("color")
    changed = replace(asset, provenance={**asset.provenance,"sha256":"0"*64})
    with pytest.raises(ValueError, match="другой фотографии"):
        photo_contract(changed)


def test_three_separate_lessons_have_paired_authored_scenes():
    assert {item.scenario_id for item in DEMONSTRATIONS} == {
        "demo.applied-coins","demo.applied-color","demo.applied-document"}
    for lesson in DEMONSTRATIONS:
        assert lesson.description and lesson.speech_text
        assert len({scene.surface for scene in lesson.scenes}) == len(lesson.scenes)
        assert all(scene.narration and scene.speech_text for scene in lesson.scenes)
        assert lesson.scenes[0].surface.endswith(".source")
        assert lesson.scenes[1].surface.endswith(".agent")
    actions = {lesson.asset_key:{scene.surface.rsplit(".",1)[1] for scene in lesson.scenes}
               for lesson in DEMONSTRATIONS}
    assert {"geometry","feature","history","relation","save"} <= actions["coins"]
    assert {"task","chain","edit","stages","graph"} <= actions["color"]
    assert {"lighting","panes","threshold","clean","ocr"} <= actions["document"]
    assert len({frozenset(value) for value in actions.values()}) == 3


def test_manifest_cannot_redirect_asset_path(tmp_path):
    asset = load_photo("color")
    record = {**asset.provenance,"file":"../outside.png"}
    (tmp_path/"manifest.json").write_text(json.dumps({"schema":"screph.applied-cv-photos/1",
                                    "assets":{"color":record}}), encoding="utf-8")
    with pytest.raises(ValueError, match="локальным файлом"):
        load_photo("color", root=tmp_path)


def test_catalog_dispatches_distinct_workflows():
    from application_test_lab.applied_cv_demo.execution import workflow_type
    assert [workflow_type(lesson.scenario_id).__name__ for lesson in DEMONSTRATIONS] == [
        "CoinsWorkflow","ColorWorkflow","DocumentWorkflow"]


def test_personal_worker_drains_before_restoration(monkeypatch):
    from application_test_lab.applied_cv_demo import execution as module
    from PySide6.QtCore import QObject
    calls = []
    jobs = SimpleNamespace(is_running=True,cancel=lambda reason:calls.append(("cancel",reason)))
    panel = SimpleNamespace(context_ports=SimpleNamespace(jobs=jobs))
    # Exercise the concrete finish override without constructing a live Selector.
    ex = module.AppliedCVExecution.__new__(module.AppliedCVExecution)
    QObject.__init__(ex)
    ex.done = False
    ex.navigation = SimpleNamespace(comparison=SimpleNamespace(panel=panel))
    ex.timer = SimpleNamespace(stop=lambda:calls.append(("timer",)))
    ex.context = SimpleNamespace(session_tainted=False)
    ex._personal_finish = ex._personal_deadline = None
    monkeypatch.setattr(module,"isValid",lambda _panel:True)
    monkeypatch.setattr(module,"monotonic",lambda:100)
    monkeypatch.setattr(module.QTimer,"singleShot",lambda _delay,_callback:calls.append(("wait",)))
    monkeypatch.setattr(module.ProgramOverviewExecution,"_finish",
                        lambda self,error="",details="",blocked=False:calls.append(("restore",error,details,blocked)))
    ex._finish("original failure","details",blocked=True)
    assert [row[0] for row in calls] == ["timer","cancel","wait"]
    ex._finish("later call")
    assert sum(row[0] == "cancel" for row in calls) == 1
    assert not any(row[0] == "restore" for row in calls)
    jobs.is_running = False
    ex._finish()
    assert calls[-1] == ("restore","original failure","details",True)
    assert not ex.context.session_tainted
    jobs.is_running = True
    ex._personal_deadline = 50
    ex._finish()
    assert ex.context.session_tainted
    assert calls[-1][0] == "restore"
    assert "personal CV worker did not stop" in calls[-1][1]
    assert calls[-1][-1] is False
