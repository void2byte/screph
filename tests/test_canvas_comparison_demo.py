"""Contracts for the new route; live Canvas qualification is a separate run."""
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from application_test_lab.journeys.canvas_comparison_content import DESCRIPTIONS, INTRO, SCENARIO_ID


def test_route_is_reachable_without_model_setup_and_has_exact_narration():
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.help_topics import get_topic
    from application_test_lab.narration import normalized_text, text_key
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.catalog import scenario_catalog
    plan = demo_plan([SCENARIO_ID], {})
    values = plan.parameters[SCENARIO_ID]
    assert values["narration_enabled"] is True
    assert values["show_hints"] is False
    assert "profile_id" not in values
    assert sum(d.scenario_id == SCENARIO_ID for d in DEMONSTRATIONS) == 1
    assert sum(d.scenario_id == SCENARIO_ID for d in scenario_catalog()) == 1
    assert SCENARIO_ID in get_topic("processing").scenario_ids
    inventory = source_texts()
    for text in (INTRO, *(row[2] for row in DESCRIPTIONS)):
        assert inventory[text_key(text)] == normalized_text(text)
    assert len({row[0] for row in DESCRIPTIONS}) == 8


def test_comparison_choice_uses_shared_visible_popup_gesture():
    from PySide6.QtCore import Qt
    from application_test_lab.journeys.canvas_comparison import ComparisonScene

    calls = []
    box = SimpleNamespace(findData=lambda value, role: 2)

    def choose(widget, value, **kwargs):
        calls.append((widget, value, kwargs))
        yield "shared-choice"

    scene = object.__new__(ComparisonScene)
    scene.ex = SimpleNamespace(presentation=SimpleNamespace(choose=choose))
    assert list(scene.choose(box, "inverted")) == ["shared-choice"]
    assert calls == [(box, "inverted", {"role": Qt.ItemDataRole.UserRole, "index": 2})]


def test_missing_comparison_choice_blocks_before_opening_popup():
    from application_test_lab.journeys.canvas_comparison import ComparisonScene
    from application_test_lab.journeys.base import PrerequisiteUnavailable

    scene = object.__new__(ComparisonScene)
    scene.ex = SimpleNamespace()  # The gesture must not be accessed.
    box = SimpleNamespace(findData=lambda value, role: -1)
    with pytest.raises(PrerequisiteUnavailable, match="Недоступен вариант"):
        list(scene.choose(box, "inverted"))


def test_factory_uses_managed_journey(qtbot, tmp_path):
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.registry import create_execution
    from application_test_lab.journeys.canvas_comparison import CanvasComparisonExecution, canvas_comparison
    parameters = demo_plan([SCENARIO_ID], {}).parameters[SCENARIO_ID]
    execution = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path), parameters=parameters)
    assert isinstance(execution, CanvasComparisonExecution)
    assert execution.journey is canvas_comparison
    assert not execution.timer.isActive()
    execution.deleteLater()


def test_closing_settings_returns_recording_host_before_feedback_event_loop(qtbot, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout, QWidget

    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.journeys.canvas_comparison import ComparisonScene

    selector = QWidget()
    dialog = QDialog(selector)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
    layout = QVBoxLayout(dialog)
    layout.addWidget(buttons)
    buttons.rejected.connect(dialog.reject)
    qtbot.addWidget(selector)
    selector.show()
    dialog.show()
    qtbot.waitExposed(dialog)

    execution = SimpleNamespace(host=dialog, selector=selector, parameters={"feedback_s": 0.2},
                                settle=lambda seconds: seconds)
    presentation = object.__new__(DemoPresentation)
    from ui_common.demo_timing import DemoTiming
    presentation.timing = DemoTiming().with_overrides(reason="Observe return to recording host", feedback=.2)
    presentation.ex, presentation.host = execution, dialog
    presentation.cursor = SimpleNamespace(click_pulse=lambda: None, stop=lambda: None,
                                          set_host=lambda _host: None,
                                          intent=lambda *_args, **_options: nullcontext())
    presentation.overlay = SimpleNamespace(set_host=lambda _host: None)
    monkeypatch.setattr(DemoPresentation, "point", lambda self, widget: iter(()))
    execution.presentation = presentation
    scene = object.__new__(ComparisonScene)
    scene.ex, scene.selector, scene.dialog = execution, selector, dialog

    closing = scene.close_settings()
    assert next(closing) == presentation.timing.before_click
    assert next(closing) == presentation.timing.click_hold
    assert next(closing) == 0.2  # feedback pause after the real button click
    assert not dialog.isVisible()
    captured_hosts = []
    QTimer.singleShot(0, lambda: captured_hosts.append((execution.host, execution.host.isVisible())))
    qtbot.waitUntil(lambda: bool(captured_hosts))
    assert captured_hosts == [(selector, True)]
    with pytest.raises(StopIteration):
        next(closing)


@pytest.mark.parametrize("kind,status,recipe,running,ready", [
    ("image", "ready", "hash", False, False),
    ("mask", "stale", "hash", False, False),
    ("mask", "ready", "", False, False),
    ("mask", "ready", "hash", True, False),
    ("mask", "ready", "hash", False, True),
])
def test_result_gate_requires_published_mask_and_idle_worker(kind, status, recipe, running, ready):
    from application_test_lab.journeys.canvas_comparison import ComparisonScene
    scene = object.__new__(ComparisonScene)
    scene.presentation_id = "working"
    scene.panel = SimpleNamespace(context_ports=SimpleNamespace(jobs=SimpleNamespace(is_running=running)))
    frame = SimpleNamespace(material_kind=kind, status=SimpleNamespace(value=status), execution_recipe_hash=recipe)
    scene.presentations = SimpleNamespace(frame=lambda _identity: frame)
    assert scene.result_ready() is ready


@pytest.mark.parametrize("mutation", ["none", "mask", "revision", "recipe", "display"])
def test_inversion_evidence_requires_same_material_and_exact_display(qapp, mutation):
    from PySide6.QtGui import QImage
    from application_test_lab.journeys.canvas_comparison import ComparisonScene, mask_digest
    from application_test_lab.guided_tour.recording import image_digest
    scene = object.__new__(ComparisonScene)
    scene.presentation_id, scene.pane_id = "working", "view_b"
    mask = np.array([[0, 255], [255, 0]], dtype=np.uint8)
    scene.mask_sha = mask_digest(mask)
    image = QImage(mask.data, 2, 2, 2, QImage.Format.Format_Grayscale8).copy()
    scene.result_image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    scene.source_digest = image_digest(image)
    scene.material_revision, scene.recipe_hash = 7, "recipe"
    displayed = scene.result_image.copy()
    if mutation != "display":
        displayed.invertPixels(QImage.InvertMode.InvertRgb)
    capture = SimpleNamespace(image=displayed, material_revision=8 if mutation == "revision" else 7,
                              execution_recipe_hash="other" if mutation == "recipe" else "recipe")
    scene.presentations = SimpleNamespace(
        frame=lambda _id: SimpleNamespace(material_payload=255-mask if mutation == "mask" else mask),
        presentation_capture_for_pane=lambda _id: capture)
    scene.selector = SimpleNamespace(canvas_controller=SimpleNamespace(
        image_source=SimpleNamespace(image=image), elements_map={}, features_map={}, edges_map={}))
    scene.markup_before = ((), (), ())
    scene.ex = SimpleNamespace(final_evidence={})
    if mutation == "none":
        scene.check_display(inverted=True)
        assert scene.ex.final_evidence["display_inversion_preserved_material"]
    else:
        with pytest.raises(AssertionError):
            scene.check_display(inverted=True)
