"""Real photographic recipes and independent checks for the distinct workflows."""
from types import SimpleNamespace
import json

import cv2
import numpy as np
import pytest

from tests.demo_photos import load_photo
from application_test_lab.applied_cv_demo.evidence import verify_photo
from application_test_lab.applied_cv_demo.color_workflow import verify_color_chain
from application_test_lab.applied_cv_demo.photo_contracts import photo_contract
from application_test_lab.applied_cv_demo.document_workflow import configured_ocr, installed_ocr, verify_document_text
from application_test_lab.applied_cv_demo.workflows_content import COLOR_SCENES, DOCUMENT_SCENES, COLOR_INTRO, DOCUMENT_INTRO
from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.service import TaskCatalogService
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import serialize_pipeline_spec
from screen_selector.cv.methods.core.types import CVFrame
from vision.cv_algorithms.lighting import apply_lighting
from vision.cv_algorithms.frame_operations import adaptive_threshold


def test_document_inspector_requires_original_pixels_and_source_frame_identity():
    from application_test_lab.applied_cv_demo.document_workflow import inspector_source_evidence
    photo = load_photo("document").image
    source = SimpleNamespace(image=photo,source_ref="source",frame_ref="frame",
                             context=SimpleNamespace(source_image_sha256="photo-hash"))
    histogram = SimpleNamespace(_source=source,image_item=SimpleNamespace(image=np.zeros((100,100),np.uint8)),
                                source_layer=lambda:"material:source")
    result = inspector_source_evidence(histogram,source,photo)
    assert result["histogram_samples"] == 10000
    assert not result["correction_applied"]
    wrong = SimpleNamespace(image=photo,source_ref="source",frame_ref="other-frame",context=source.context)
    histogram._source = wrong
    with pytest.raises(AssertionError,match="другой исходник"):
        inspector_source_evidence(histogram,source,photo)
    wrong.frame_ref = source.frame_ref
    wrong.image = load_photo("coins").image
    with pytest.raises(AssertionError,match="другой исходник"):
        inspector_source_evidence(histogram,source,photo)


def test_feature_asset_crop_uses_original_photo_bounds_not_whole_photo(tmp_path):
    from application_test_lab.applied_cv_demo.canvas_workflow import verify_feature_crop
    photo = load_photo("coins").image
    bounds = (365,95,450,210)
    path = tmp_path/"crop.png"
    assert photo.copy(365,95,85,115).save(str(path))
    assert verify_feature_crop(path,photo,bounds,output=tmp_path).size() == photo.copy(365,95,85,115).size()
    assert photo.save(str(path))
    with pytest.raises(AssertionError,match="фрагменту монеты"):
        verify_feature_crop(path,photo,bounds,output=tmp_path)


def test_pipeline_cleanup_bridge_uses_overview_evidence_owner():
    from PySide6.QtCore import QObject
    from application_test_lab.applied_cv_demo.color_workflow import PipelineCleanupBridge
    ex = QObject()
    ex.panel,ex.selector,ex.context = object(),object(),SimpleNamespace(session_tainted=False)
    ex.final_evidence = {}
    hosts = []
    ex.set_host = hosts.append
    bridge = PipelineCleanupBridge(ex)
    bridge.metadata["cv_pipeline_cleanup"] = {"owner_idle":True}
    bridge.set_host(ex.selector)
    assert ex.final_evidence == {"cv_pipeline_cleanup":{"owner_idle":True}}
    assert bridge.metadata is ex.final_evidence
    assert bridge.context is ex.context
    assert hosts == [ex.selector]


@pytest.mark.parametrize("outcome", ["passed", "missing_pixels", "cancelled"])
def test_color_stage_list_scrolls_and_restores_editor_after_every_outcome(qtbot, monkeypatch, outcome):
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QEnterEvent, QImage
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
    from application_test_lab.applied_cv_demo import color_workflow
    from application_test_lab.applied_cv_demo.color_workflow import ColorWorkflow
    from application_test_lab.guided_tour.visibility import clipped_rect
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.journeys.base import AwaitCondition
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
    from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor

    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    owner = QWidget()
    owner.resize(1280, 800)
    qtbot.addWidget(owner)
    editor = PipelineEditor(owner)
    layout = QVBoxLayout(owner)
    layout.addWidget(editor)
    steps = [StepSpec(id=kind, type=kind) for kind in ("hsv_mask", "morph", "extract_contours")]
    editor.hydrate_spec(PipelineSpec(steps=steps))
    editor.steps_list.setMaximumHeight(280)
    before = serialize_pipeline_spec(editor.get_spec())
    owner.pipeline_editor = SimpleNamespace(linear_editor=editor, get_spec=editor.get_spec)
    owner._pipeline_frame = SimpleNamespace(metrics={"runtime": "linear_pipeline"})
    image = QImage(16, 16, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    owner._pipeline_step_previews = [dict(id=step.id, type=step.type,
        qimg=None if outcome == "missing_pixels" and step is steps[-1] else image)
        for step in steps]
    owner.show()
    qtbot.waitExposed(owner)
    ex = SimpleNamespace(selector=owner, parameters={"show_hints": False, "reduced_motion": True},
        cancel=lambda: None, defer=lambda _callback: None,
        settle=lambda _seconds: AwaitCondition(lambda: True, "", 0., 0.),
        wait=lambda predicate, *_args: SimpleNamespace(predicate=predicate))
    ex.presentation = DemoPresentation(ex, owner)
    ex.set_host = ex.presentation.set_host
    flow = object.__new__(ColorWorkflow)
    flow.ex, flow.panel, flow.linear, flow.editor, flow.gallery = ex, owner, editor, owner.pipeline_editor, None
    clicked_last = []
    clicked_cards = []
    original_click = ex.presentation.click

    def click(widget, **kwargs):
        if widget in editor._step_cards.values():
            clicked_cards.append(widget)
        if widget is editor._step_cards[steps[-1].id]:
            point = kwargs["position"]()
            assert point == QPoint(12, widget.height() - 12)
            assert clipped_rect(widget, ex.presentation.host).contains(point)
            clicked_last.append(editor.steps_list.verticalScrollBar().value())
        yield from original_click(widget, **kwargs)

    def leave_card(_widget, _point):
        if clicked_cards:
            QApplication.sendEvent(clicked_cards[-1], QEvent(QEvent.Type.Leave))

    # Enter and Leave are sent to the card: the test neither needs nor moves the real cursor.
    monkeypatch.setattr(color_workflow, "QTest", SimpleNamespace(mouseMove=leave_card))
    ex.presentation.click = click
    original_key = ex.presentation.key
    hover_reopened = []

    def key(widget, key, **kwargs):
        yield from original_key(widget, key, **kwargs)
        # A real Enter can reopen the preview after Escape. Retain that timer
        # behavior, which a fast generator-only test would otherwise miss.
        if key == Qt.Key.Key_Escape and flow.gallery is not None:
            card = clicked_cards[-1]
            point = QPoint(12, card.height() - 12)
            QApplication.sendEvent(card, QEnterEvent(QPointF(point), QPointF(point), QPointF(card.mapToGlobal(point))))
            qtbot.waitUntil(flow.gallery._hover_popup.isVisible)
            hover_reopened.append(True)

    ex.presentation.key = key
    generator = flow.stages()
    try:
        while True:
            try:
                wait = next(generator)
            except StopIteration as result:
                assert outcome == "passed"
                assert [row["stage_id"] for row in result.value] == [step.id for step in steps]
                break
            except AssertionError as error:
                assert outcome == "missing_pixels" and "пиксели" in str(error)
                break
            if wait is not None:
                qtbot.waitUntil(wait.predicate)
            QApplication.processEvents()
            if outcome == "cancelled" and flow.gallery is not None:
                generator.close()
                break
        dialog = owner._pipeline_stage_gallery_window
        assert flow.gallery is None and dialog.isHidden()
        assert dialog._attached_editor is None and editor.parentWidget() is owner
        assert ex.presentation.host is owner and layout.indexOf(editor) == 0
        assert serialize_pipeline_spec(editor.get_spec()) == before
        if outcome != "cancelled":
            assert len(clicked_last) == 1 and clicked_last[0] > 0
            assert len(hover_reopened) == (3 if outcome == "passed" else 2)
    finally:
        generator.close()
        ex.presentation.close()


@pytest.mark.parametrize("already_dismissed", [False, True])
def test_document_acknowledges_ocr_notice_before_threshold_choice(qtbot, tmp_path, already_dismissed):
    from PySide6.QtWidgets import QApplication, QComboBox, QDockWidget, QVBoxLayout, QWidget
    from shiboken6 import isValid
    from application_test_lab.applied_cv_demo.document_workflow import DocumentWorkflow
    from application_test_lab.dialog_guard import LiveDialogGuard
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation

    owner = QWidget()
    owner.resize(800, 600)
    qtbot.addWidget(owner)
    combo = QComboBox(owner)
    combo.addItem("Lighting", "Lighting")
    combo.addItem("Adaptive threshold", "AdaptiveThreshold")
    owner.capture_dock = QDockWidget(owner)
    layout = QVBoxLayout(owner)
    layout.addWidget(combo)
    layout.addWidget(owner.capture_dock)
    owner.show()
    qtbot.waitExposed(owner)
    guard = LiveDialogGuard(tmp_path, parent=owner)
    guard.start()
    ex = SimpleNamespace(selector=owner, parameters={"show_hints": False, "reduced_motion": True},
        context=SimpleNamespace(dialog_guard=guard), final_evidence={}, cancel=lambda: None,
        defer=lambda _callback: None, settle=lambda _seconds: None,
        wait=lambda predicate, *_args: SimpleNamespace(predicate=predicate))
    ex.presentation = DemoPresentation(ex, owner)
    ex.set_host = ex.presentation.set_host
    flow = object.__new__(DocumentWorkflow)
    flow.ex, flow.prepared, flow.ocr_notice = ex, True, None
    flow.definition = SimpleNamespace(scenes=DOCUMENT_SCENES)
    finished = []

    def run(generator):
        try:
            for wait in generator:
                if wait is not None:
                    qtbot.waitUntil(wait.predicate)
                else:
                    QApplication.processEvents()
        finally:
            generator.close()

    try:
        flow.show_ocr_unavailable()
        notice = flow.ocr_notice
        notice.finished.connect(finished.append)
        qtbot.waitExposed(notice)
        assert notice.isVisible() and ex.presentation.host is notice
        if already_dismissed:
            notice.accept()
            qtbot.waitUntil(lambda: not isValid(notice) or not notice.isVisible())
        run(flow.prepare("document.threshold"))
        assert finished and (not isValid(notice) or not notice.isVisible())
        assert flow.ocr_notice is None and ex.presentation.host is owner
        assert QApplication.activeModalWidget() is None
        assert ex.final_evidence["document_ocr_notice"] == dict(
            acknowledged=not already_dismissed, notice_closed=True, before_scene="document.threshold")
        run(ex.presentation.choose(combo, "AdaptiveThreshold"))
        assert combo.currentData() == "AdaptiveThreshold"
    finally:
        flow.close_ocr_notice()
        ex.presentation.close()
        guard.close()


def test_saved_coin_project_requires_parameters_photo_geometry_and_relation(tmp_path):
    from copy import deepcopy
    from application_test_lab.applied_cv_demo.canvas_workflow import verify_saved_coin_authoring
    from application_test_lab.guided_tour.recording import image_digest
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    photo = load_photo("coins").image
    assert photo.save(str(tmp_path/"source.png"))
    geometry = {"type":"ellipse","bbox":{"x":300,"y":38,"w":240,"h":240}}
    detail = {"type":"rect","bbox":{"x":365,"y":95,"w":85,"h":115}}
    edge = {"source":{"kind":"element","id":"coin"},"target":{"kind":"feature","id":"detail"},"edge_type":"association"}
    expected = {"gui_elements":{"coin":{"geometry":geometry}},"image_features":{"detail":{"geometry":detail}},"edges":{"edge":edge}}
    payload = {"cv_delivery":CVDeliveryProfile().to_dict(),
               "gui_elements":[{"id":"coin","geometry":{**geometry,"source":{"revision":"published-affinity"}}}],
               "image_features":[{"id":"detail","geometry":detail}],"edges":[{"id":"edge",**edge}]}
    package = SimpleNamespace(project_dir=str(tmp_path),base_screenshot_rel_path="source.png",payload=payload)
    assert verify_saved_coin_authoring(package,expected,image_digest(photo))["delivery_mode"] == "parameters"
    for change in ("delivery","geometry","feature","relation","photo"):
        invalid = deepcopy(package)
        expected_digest = image_digest(photo)
        if change == "delivery":
            invalid.payload["cv_delivery"] = CVDeliveryProfile(mode="code").to_dict()
        elif change == "geometry":
            invalid.payload["gui_elements"][0]["geometry"]["type"] = "rect"
        elif change == "feature":
            invalid.payload["image_features"] = []
        elif change == "relation":
            invalid.payload["edges"][0]["target"]["id"] = "wrong-feature"
        else:
            expected_digest = "wrong-pixels"
        with pytest.raises(AssertionError):
            verify_saved_coin_authoring(invalid,expected,expected_digest)


def test_real_color_task_chain_preserves_red_and_removes_orange():
    asset = load_photo("color")
    contract = photo_contract(asset)
    image = cv2.imread(str(asset.path))
    x,y,w,h = contract.roi
    roi = image[y:y+h,x:x+w]
    service = TaskCatalogService(build_builtin_task_catalog())
    params = dict(h_min=0,h_max=25,s_min=100,v_min=35,cleanup_kernel=3)
    initial = service.create_native_draft("cv.segment_by_color",recipe_id="cv.recipe.segment_by_color.hsv",parameter_values=params)
    adjusted = service.create_native_draft("cv.segment_by_color",recipe_id="cv.recipe.segment_by_color.hsv",parameter_values={**params,"h_max":8})
    outputs = []
    for spec in (initial,adjusted):
        frame,trace = run_pipeline_on_frame_traced(CVFrame.from_roi_image(roi),spec)
        assert [row["type"] for row in trace] == ["hsv_mask","morph","extract_contours"]
        assert all(row["status"] == "ok" and row["source_identity_stable"] for row in trace)
        assert frame.contours
        assert np.array_equal(frame.base_image,roi)
        outputs.append(frame.mask)
    checks = verify_photo(outputs[1],contract,final=True,previous=outputs[0])
    assert checks["changed_pixels"] > 0
    # The publication signal carries a CV payload and a distinct job envelope.
    # Keep their real types so a nonexistent CVApplyRequest.job_id cannot pass.
    from runtime.qt_jobs import JobRequest, JobResult, JobStatus
    from screen_selector.cv.async_ops.processing import (
        CVApplyRequest, CVApplyWorkerResult, CVApplyPublication, readonly_image_snapshot,
    )
    from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
    from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
    snapshot = CVPanelInputSnapshot(image=roi,rect=(x,y,w,h),
        canonical_source_ref="photo:"+contract.sha256,source_revision=0,context_revision=0)
    pipeline = serialize_pipeline_spec(adjusted)
    pipeline_json = json.dumps(pipeline,sort_keys=True)
    recipe = DefaultCVPanelRecipePort().capture(panel=None,input_snapshot=snapshot,
        mode="Pipeline",ui_mode="pipeline_linear",params={},pipeline_json=pipeline_json,
        method_flow_json="",settings_snapshot={},recipe_id="applied-color",presentation=False)
    token = snapshot.roi_input_token_payload()
    request = CVApplyRequest(image=readonly_image_snapshot(roi),mode="Pipeline",
        ui_mode="pipeline_linear",pipeline_runtime="",params_json="{}",settings_json="{}",
        owner_id="main-roi",context_revision="selection-r1",roi_rect=(x,y,w,h),
        input_token_json=json.dumps(token),pipeline_json=pipeline_json,
        execution_recipe_json=json.dumps(recipe.to_dict()),execution_recipe_hash=recipe.recipe_hash)
    result = JobResult(JobRequest("color-job","cv.apply",1,"selection-r1",0,None),
        JobStatus.SUCCEEDED,CVApplyWorkerResult(request,frame))
    publication = CVApplyPublication(True,"",recipe.recipe_hash)
    expected = dict(owner=request.owner_id,context=request.context_revision,rect=(x,y,w,h),
        lineage=snapshot.lineage,pipeline=pipeline,image=roi,token=token)
    accepted,_ = verify_color_chain(expected,(request,result,publication,frame.mask))
    assert np.array_equal(accepted,outputs[1])


def test_workflows_have_distinct_paired_authored_actions():
    for intro,scenes in ((COLOR_INTRO,COLOR_SCENES),(DOCUMENT_INTRO,DOCUMENT_SCENES)):
        assert len(intro) == 3 and all(intro)
        assert len(scenes) == len({item.surface for item in scenes})
        assert all(item.narration and item.speech_text for item in scenes)
        assert all("фотореал" not in item.speech_text.lower() for item in scenes)
    assert {item.surface.split(".")[1] for item in COLOR_SCENES} - {item.surface.split(".")[1] for item in DOCUMENT_SCENES} == {"task","chain","edit","stages","graph"}


def test_document_without_ocr_reuses_prepared_conditional_voice_in_final_scene():
    from application_test_lab.applied_cv_demo.document_workflow import DocumentWorkflow
    from application_test_lab.narration_catalog import source_texts
    navigation = object.__new__(DocumentWorkflow)
    defaults = {"speech_text":DOCUMENT_SCENES[-1].speech_text,"title":"result"}
    navigation.ocr_evidence = {"ocr_executed":False}
    conditional = navigation.scene_defaults("document.result",defaults)
    assert conditional["speech_text"] == DOCUMENT_SCENES[-2].speech_text
    assert conditional["speech_text"] in source_texts(["demo.applied-document"]).values()
    assert defaults["speech_text"] == DOCUMENT_SCENES[-1].speech_text
    navigation.ocr_evidence = {"ocr_executed":True}
    assert navigation.scene_defaults("document.result",defaults) == defaults


def test_ocr_unconfigured_runtime_is_reported_without_execution():
    assert installed_ocr(SimpleNamespace(tesseract_path=""))[0] is False


def test_missing_selected_ocr_is_observed_without_loading_operation_settings(monkeypatch):
    from runtime.dependencies.service import RuntimeDependencyService, RuntimeDependencyServiceError
    from screen_selector.cv.methods.text_ocr.settings_access import TextOCRSettings
    settings = SimpleNamespace(get_setting=lambda *_args, **_kwargs: "")
    def unavailable(_self, component):
        assert component == "ocr.runtime"
        raise RuntimeDependencyServiceError("Selected local OCR runtime is missing")
    monkeypatch.setattr(RuntimeDependencyService,"executable_path_for_component",unavailable)
    monkeypatch.setattr(TextOCRSettings,"load",lambda *_args, **_kwargs: pytest.fail("Unavailable OCR was requested"))
    available,reason = configured_ocr(settings)
    assert not available and "missing" in reason


def test_explicit_ocr_path_is_probed_without_selecting_another_runtime(monkeypatch):
    from runtime.dependencies.service import RuntimeDependencyService
    selected = "configured-tesseract.exe"
    settings = SimpleNamespace(get_setting=lambda *_args, **_kwargs: selected)
    monkeypatch.setattr(RuntimeDependencyService,"executable_path_for_component",
                        lambda *_args: pytest.fail("Explicit OCR source was replaced"))
    paths = []
    def probe(value):
        paths.append(value.tesseract_path)
        return True,""
    monkeypatch.setattr("application_test_lab.applied_cv_demo.document_workflow.installed_ocr",probe)
    assert configured_ocr(settings) == (True,"")
    assert paths == [selected]


def test_document_working_image_and_original_threshold_have_distinct_inputs():
    asset = load_photo("document")
    contract = photo_contract(asset)
    source = cv2.imread(str(asset.path))
    before = source.copy()
    corrected,_metrics = apply_lighting(source,contrast=1.15,gamma=.9)
    assert corrected.shape == source.shape
    assert not np.array_equal(corrected,source)
    assert np.array_equal(source,before)
    x,y,w,h = contract.roi
    original_roi = source[y:y+h,x:x+w]
    initial = adaptive_threshold(original_roi,contract.initial_params)["mask"]
    adjusted = adaptive_threshold(original_roi,{**contract.initial_params,contract.changed_parameter:contract.changed_value})["mask"]
    checks = verify_photo(adjusted,contract,final=True,previous=initial)
    assert checks["changed_pixels"] > 0


def test_ocr_requires_installed_language(monkeypatch,tmp_path):
    executable = tmp_path/"tesseract.exe"
    executable.write_bytes(b"not executable")
    def probe(args,**kwargs):
        assert args == [str(executable),"--list-langs"]
        return SimpleNamespace(returncode=0,stdout="List of available languages:\nrus\n")
    monkeypatch.setattr("application_test_lab.applied_cv_demo.document_workflow.subprocess.run",probe)
    assert installed_ocr(SimpleNamespace(tesseract_path=str(executable)))[0] is False


def test_document_ocr_checks_actual_printed_fields():
    text = "MAINTENANCE CHECK Pump A Pressure 2.4 bar Valve B CLOSED Filter C 2026-11 Motor D 1450 rpm Tank E 68 Operator Shift 03"
    assert verify_document_text(text)["recognized_fields"]
    with pytest.raises(AssertionError,match="2.4"):
        verify_document_text(text.replace("2.4","9.9"))
