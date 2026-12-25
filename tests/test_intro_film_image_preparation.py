"""Fail closed on stale lighting and semantically wrong GrabCut output."""
from types import SimpleNamespace as NS
from pathlib import Path

import numpy as np
import pytest

from application_test_lab.intro_film.image_preparation import (
    PartsImagePreparation, SEGMENTATION_PATCHES, SEGMENTATION_ROI, SEGMENTATION_PARAMS,
    segmentation_evidence,
)


ROI = SEGMENTATION_ROI


def reviewed_patch_mask():
    x0, y0, width, height = ROI
    mask = np.zeros((height, width), np.uint8)
    for _name, (x, y, w, h), minimum, _maximum in SEGMENTATION_PATCHES:
        if minimum:
            mask[y-y0:y-y0+h, x-x0:x-x0+w] = 255
    return mask


def test_segmentation_checks_record_observed_foreground_and_background():
    mask = reviewed_patch_mask()
    checks = segmentation_evidence(mask, ROI, {"fg_pixels": int(np.count_nonzero(mask))})
    assert checks["foreground_pixels"] == 500
    assert checks["background_pixels"] == mask.size-500
    assert checks["patches"]["workbench_beside_bushing"]["foreground_fraction"] == 0
    assert checks["qualified_factory_inspection"] is False


@pytest.mark.parametrize("kind", ["empty", "all", "wrong_background", "wrong_metal", "nonbinary", "shape"])
def test_segmentation_rejects_unhelpful_or_wrong_masks(kind):
    mask = reviewed_patch_mask()
    if kind == "empty":
        mask[:] = 0
    elif kind == "all":
        mask[:] = 255
    elif kind == "wrong_background":
        mask[210-ROI[1]:230-ROI[1], 395-ROI[0]:415-ROI[0]] = 255
    elif kind == "wrong_metal":
        mask[215-ROI[1]:235-ROI[1], 300-ROI[0]:325-ROI[0]] = 0
    elif kind == "nonbinary":
        mask[0, 0] = 127
    elif kind == "shape":
        mask = mask[:-1]
    with pytest.raises(AssertionError):
        segmentation_evidence(mask, ROI, {"fg_pixels": int(np.count_nonzero(mask))})


def test_segmentation_rejects_metrics_or_roi_from_another_run():
    mask = reviewed_patch_mask()
    with pytest.raises(AssertionError, match="Метрика"):
        segmentation_evidence(mask, ROI, {"fg_pixels": 1})
    with pytest.raises(AssertionError, match="участок"):
        segmentation_evidence(mask, (500, ROI[1], ROI[2], ROI[3]), {"fg_pixels": 500})


def test_actual_grabcut_on_reviewed_photo_and_gesture_rounding():
    """Exercise the shipped CPU algorithm and independent material patches."""
    import cv2
    from vision.cv_algorithms.segmentation import run_grabcut
    path = Path(__file__).resolve().parents[1]/"experiments/intro_film/media/machine-parts/parts-01.png"
    if not path.is_file():
        pytest.skip("film recordings are not part of the open-source tree")
    image = cv2.imread(str(path))
    assert image is not None
    for shift in (0, -2, 2):
        x, y, width, height = ROI
        roi = (x+shift, y+shift, width, height)
        input_pixels = image[y+shift:y+shift+height, x+shift:x+shift+width].copy()
        before = input_pixels.copy()
        mask, metrics = run_grabcut(input_pixels, iterations=SEGMENTATION_PARAMS["iterations"],
                                   rect_margin_pct=SEGMENTATION_PARAMS["rect_margin_pct"])
        checks = segmentation_evidence(mask, roi, metrics)
        assert .25 < checks["foreground_fraction"] < .65
        assert np.array_equal(input_pixels, before)


def preview_owner():
    owner = PartsImagePreparation.__new__(PartsImagePreparation)
    pixels = np.full((4, 5, 3), 110, np.uint8)
    params = {"brightness": 10, "contrast": 1.15, "gamma": .85}
    owner.preview_packet = {"revision": 8, "params": dict(params), "image": pixels.copy()}
    owner.lighting = NS(dialog=NS(controller=NS(_revision=8), get_params=lambda: params,
                                  _preview_valid=True, _result_image=pixels))
    return owner


def test_lighting_preview_requires_current_revision_params_and_pixels():
    owner = preview_owner()
    assert owner._verify_lighting_preview()["preview_revision"] == 8
    owner.lighting.dialog.controller._revision = 9
    with pytest.raises(AssertionError, match="устаревший"):
        owner._verify_lighting_preview()
    owner = preview_owner()
    owner.preview_packet["params"]["gamma"] = 1.0
    with pytest.raises(AssertionError):
        owner._verify_lighting_preview()
    owner = preview_owner()
    owner.preview_packet["image"][:] = 220
    with pytest.raises(AssertionError):
        owner._verify_lighting_preview()


def test_input_guard_rejects_changed_source_or_lineage():
    owner = PartsImagePreparation.__new__(PartsImagePreparation)
    pixels = np.zeros((4, 5, 3), np.uint8)
    snapshot = NS(image=pixels.copy(), lineage="first-source")
    owner.nav = NS(lineage="first-source", input_pixels=pixels)
    owner.panel = NS(context_ports=NS(input=NS(capture_selected_roi=lambda _panel: snapshot)))
    assert owner._input() is snapshot
    snapshot.lineage = "replacement-source"
    with pytest.raises(AssertionError):
        owner._input()
    snapshot.lineage = "first-source"
    snapshot.image[0, 0] = 255
    with pytest.raises(AssertionError):
        owner._input()


def test_sections_do_not_yield_from_cleanup_on_generator_close(monkeypatch):
    """Closing a paused scene must execute restoration without another UI wait."""
    owner = PartsImagePreparation.__new__(PartsImagePreparation)
    events = []
    owner.ex = NS(presentation=NS(panel_focus=NS(restore=lambda: iter(["forbidden-cleanup-yield"]))))
    def active_apply():
        yield "operation-in-progress"
    def prepare(surface):
        assert surface == "lighting_apply"
        events.append("prepared")
        yield from ()
    owner.lighting = NS(apply=active_apply, prepare=prepare)
    owner._restore = lambda: events.append("restored")
    monkeypatch.setattr("application_test_lab.intro_film.image_preparation.finish_speaking", lambda _ex: iter(()))
    scene = owner.lighting_apply_restore()
    assert next(scene) == "operation-in-progress"
    scene.close()
    assert events == ["prepared", "restored"]


def test_recovery_deletes_only_temporary_region_through_owner_and_restores_original_selection():
    owner = PartsImagePreparation.__new__(PartsImagePreparation)
    events = []
    original = NS(id="parts", pixels=np.ones((3, 3), np.uint8))
    canvas = NS(elements_map={"parts": original, "temporary": NS(id="temporary")},
                selection_subject=NS(id="temporary"))
    def selection(subject):
        events.append(("select", subject.id))
        canvas.selection_subject = subject
    def delete():
        events.append(("owner_delete", canvas.selection_subject.id))
        canvas.elements_map.pop(canvas.selection_subject.id)
    canvas.clear_selection_set = lambda **kwargs: events.append(("clear", kwargs["reason"]))
    canvas.set_selection_subject = selection
    canvas.element_controller = NS(delete_selected_element=delete)
    owner.ex = NS(scene=NS(canvas=canvas))
    owner.nav = NS(element_id="parts")
    owner.region_navigation = NS(element_id="temporary")
    owner.preview_connection = owner.lighting = owner.state = None
    owner._restore()
    assert events == [("clear", "intro_film_segmentation_cleanup"), ("select", "temporary"),
                      ("owner_delete", "temporary"), ("select", "parts")]
    assert canvas.elements_map == {"parts": original}
    assert np.all(original.pixels == 1)
    assert owner.region_navigation is None


def test_successful_segmentation_cleanup_uses_visible_delete_owner_with_confirmations(qtbot, monkeypatch):
    """A focus-sensitive raw Canvas key must not strand the temporary region."""
    from contextlib import contextmanager
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget, QPushButton, QVBoxLayout
    selector = QWidget()
    qtbot.addWidget(selector)
    layout = QVBoxLayout(selector)
    select = QPushButton("Select", selector)
    select.setObjectName("ToolsPanelModeButton_select")
    delete = QPushButton("Delete", selector)
    original_region = QPushButton("Original region", selector)
    for widget in (select, delete, original_region):
        layout.addWidget(widget)
    selector.tools_panel = NS(delete_btn=delete)
    selector.show()
    canvas = NS(mode=NS(value="select"), elements_map={"original": NS(id="original"),
                "temporary": NS(id="temporary")}, selection_subject=NS(id="temporary"))
    contexts, operations = [], []
    @contextmanager
    def discard(_ex):
        contexts.append("discard")
        try:
            yield
        finally:
            contexts.remove("discard")
    @contextmanager
    def confirm(subject):
        assert subject.id == "temporary"
        contexts.append("confirm")
        try:
            yield
        finally:
            contexts.remove("confirm")
    def remove():
        assert contexts == ["discard", "confirm"]
        operations.append(("delete_owner", canvas.selection_subject.id))
        canvas.elements_map.pop(canvas.selection_subject.id)
    delete.clicked.connect(remove)
    original_region.clicked.connect(lambda: setattr(canvas, "selection_subject", NS(id="original")))
    def click(widget, **_kwargs):
        yield "before-real-click"
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    def wait(predicate, _label, _timeout):
        assert predicate()
        return "owner-readback"
    owner = PartsImagePreparation.__new__(PartsImagePreparation)
    owner.ex = NS(selector=selector, presentation=NS(click=click), wait=wait,
        scene=NS(canvas=canvas, view=original_region, confirm_delete=confirm,
                 point=lambda *_: QPoint(), key=lambda *_: pytest.fail("Raw Delete key is not a demonstrated owner action")),
        final_evidence={"parts_segmentation": {}})
    owner.nav = NS(element_id="original", contract=NS(roi=(0, 0, 10, 10)))
    owner.region_navigation = NS(element_id="temporary")
    owner._input = lambda: canvas.selection_subject.id == "original"
    monkeypatch.setattr("application_test_lab.intro_film.parameter_decision.discard_transient_parameters", discard)
    list(owner._return_to_parts_region())
    assert operations == [("delete_owner", "temporary")]
    assert canvas.elements_map.keys() == {"original"}
    assert canvas.selection_subject.id == "original"
    assert owner.region_navigation is None and not contexts
    assert owner.ex.final_evidence["parts_segmentation"] == {
        "temporary_region_removed": True, "parts_input_restored": True}
