from __future__ import annotations

from copy import deepcopy
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QObject, Qt
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import (
    IndustrialFrameInput,
    IndustrialInputBundle,
)
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.execution_recipe import industrial_codegen_recipe_ir
from screen_selector.cv.industrial.store import IndustrialCvRunStore
from screen_selector.cv.panel.industrial_workspace import (
    open_industrial_component_evidence,
)
from screen_selector.cv.inspection.components import (
    ComponentEvidenceInspector,
    ComponentEvidenceSelectionModel,
    component_evidence_overlay,
)
from screen_selector.cv.inspection.contracts import InspectionRequest
from screen_selector.cv.methods.connected_components.method import (
    ConnectedComponentsCVMethod,
)
from screen_selector.selector.application.canvas.presentations.resolver import (CanvasPresentationResolver)
from screen_selector.selector.application.component_evidence import (
    build_component_evidence_session,
    load_component_evidence_images,
    open_component_evidence_session,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationSampleability,
    CanvasPresentationStatus,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.image_inspection.compare_evidence_widget import (
    CompareEvidenceWidget,
)


def _image() -> np.ndarray:
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    cv2.rectangle(image, (6, 8), (20, 23), (80, 120, 180), -1)
    cv2.rectangle(image, (35, 12), (37, 14), (220, 220, 220), -1)
    return image


def _execution(*, with_roi: bool = False):
    steps = []
    if with_roi:
        steps.append(
            IndustrialActionStep(
                id="roi",
                step_type="roi_extract",
                params={"source": "action.roi"},
            )
        )
    steps.extend(
        (
            IndustrialActionStep(
                id="threshold",
                step_type="threshold_mask",
                params={"method": "fixed", "threshold": 10, "invert": False},
            ),
            IndustrialActionStep(
                id="components",
                step_type="connected_components",
                params={"connectivity": 8, "area_min": 20, "area_max": 500},
            ),
        )
    )
    plan = IndustrialCvPlan(
        plan_id="component-evidence-plan",
        actions=(
            IndustrialAction(
                action_id="components-action",
                action_type="connected_components",
                source_ref="frame",
                roi={"space": "image_px", "x": 4, "y": 5, "w": 30, "h": 30}
                if with_roi
                else {},
                steps=tuple(steps),
            ),
        ),
    )
    frame = IndustrialFrameInput(
        "frame",
        _image(),
        metadata={
            "canonical_source_ref": "canvas-source",
            "input_presentation_id": "source",
            "source_revision": 7,
            "context_revision": 9,
            "material_revision": 3,
        },
    )
    return IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle((frame,)),
        run_id="component-evidence-run",
    )


class _Canonical(QObject):
    def __init__(self):
        super().__init__()
        image = QImage(64, 48, QImage.Format.Format_RGBA8888)
        image.fill(QColor(20, 30, 40))
        self.image_source = CanvasImageSource.from_qimage(
            image, source_ref="canvas-source"
        )
        self.source_revision = 7
        self.context_revision = 9


def _session(execution):
    run = execution.run.to_dict()
    industrial = run["outputs"]["components-action"]["data"]["industrial"]
    material = execution.evidence_materials["components-action"]
    return build_component_evidence_session(
        run_id=run["run_id"],
        action_id="components-action",
        industrial_payload=industrial,
        source_image=_image(),
        component_mask=material["component_mask"],
        intensity_source_image=material["component_source_image"],
        execution_recipe=run["execution_recipes"]["components-action"],
        canonical_source_ref="canvas-source",
        source_revision=7,
        context_revision=9,
    )


def _report(session):
    spec = session.specs[0]
    supplied = {
        **dict(spec.provenance),
        "_source_revision": 7,
        "_context_revision": 9,
        "_presentation_status": "ready",
    }
    return ComponentEvidenceInspector(lambda _presentation_id: supplied)(
        InspectionRequest(spec.presentation_id, 7, 9)
    )


def test_component_run_keeps_legacy_output_and_adds_exact_reproducible_evidence():
    execution = _execution()
    run = execution.run.to_dict()
    industrial = run["outputs"]["components-action"]["data"]["industrial"]

    assert [item["component_id"] for item in industrial["components"]] == [
        "component_001"
    ]
    assert [item["evidence_id"] for item in industrial["component_evidence"]] == [
        "cc_label_1",
        "cc_label_2",
    ]
    assert [item["accepted"] for item in industrial["component_evidence"]] == [
        True,
        False,
    ]
    assert industrial["component_evidence_links"] == [
        {"evidence_id": "cc_label_1", "component_id": "component_001"}
    ]
    context = industrial["component_evidence_context"]
    recipe = run["execution_recipes"]["components-action"]
    assert context["execution_recipe_hash"] == recipe["recipe_hash"]
    assert context["source_revision"] == 7
    assert context["material_revision"] == 3
    assert context["mask_size"] == [64, 48]
    assert "labels" not in json.dumps(run)
    assert "compiled_result_values" not in run["outputs"]["components-action"]["artifacts"]
    assert execution.evidence_materials["components-action"]["component_mask"].shape == (48, 64)
    assert recipe["lineage"]["canonical_source_ref"] == "canvas-source"
    assert recipe["lineage"]["source_revision"] == 7
    assert recipe["lineage"]["context_revision"] == 9
    assert recipe["inputs"][0]["source_revision"] == 7
    assert recipe["inputs"][0]["context_revision"] == 9

    steps = recipe["nodes"][-1]["steps"]
    assert steps[-1]["method_key"] == "connected_components"
    assert steps[-1]["params"] == {
        "connectivity": 8,
        "area_max": 500,
        "area_min": 20,
    }
    contract = recipe["declared_output_contract"]["component_evidence"]
    assert contract["component_step_id"] == "components"
    assert contract["mask_ancestor_step_ids"] == ["threshold"]

    ir = industrial_codegen_recipe_ir(run, action_id="components-action")
    assert ir.recipe_hash == recipe["recipe_hash"]
    assert ir.nodes[-1].steps[-1].params["area_min"] == 20


@pytest.mark.parametrize("with_roi", [False, True])
def test_component_canvas_boxes_keep_evidence_in_its_own_pixel_space(with_roi):
    execution = _execution(with_roi=with_roi)
    assert execution.run.status == "completed", execution.run.diagnostics
    data = execution.run.outputs["components-action"]["data"]
    component = data["industrial"]["components"][0]
    canvas_box = data["elements"][0]

    assert canvas_box["component_id"] == component["component_id"]
    assert canvas_box["bbox_format"] == "xywh"
    assert canvas_box["bbox"] == {"x": 6, "y": 8, "width": 15, "height": 16}
    assert "centroid" not in canvas_box and "space" not in canvas_box
    assert component["space"] == "current_px"
    assert component["bbox"] == {
        "x": 2 if with_roi else 6,
        "y": 3 if with_roi else 8,
        "width": 15,
        "height": 16,
    }
    assert component["centroid"] == {
        "x": 9.0 if with_roi else 13.0,
        "y": 10.5 if with_roi else 15.5,
    }
    if with_roi:
        assert data["payload_spaces"]["elements"] == "base_roi"
        assert data["payload_spaces"]["data.elements"] == "base_roi"
    material = execution.evidence_materials["components-action"]
    assert material["component_mask"].shape == ((30, 30) if with_roi else (48, 64))


def test_industrial_and_general_adapters_each_label_once(monkeypatch):
    original = cv2.connectedComponentsWithStats
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(cv2, "connectedComponentsWithStats", counted)
    _execution()
    assert len(calls) == 1
    calls.clear()

    result = ConnectedComponentsCVMethod().run(
        None,
        _image(),
        {
            "thresh_method": "otsu",
            "area_min": 1,
            "area_max": 10_000,
            "result_mode": "structures",
            "output_mode": "auto",
        },
    )
    assert result.mask is not None
    assert len(calls) == 1


def test_component_artifacts_round_trip_and_session_never_relabels(monkeypatch, tmp_path):
    execution = _execution()
    store = IndustrialCvRunStore.at(tmp_path / "store", session_id="session")
    stored = store.persist(execution)
    payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    source, mask, intensity, diagnostics = load_component_evidence_images(
        payload,
        run_root=run_root,
        action_id="components-action",
    )
    assert diagnostics == ()
    assert source is not None and mask is not None and intensity is not None
    assert set(np.unique(mask)) <= {0, 255}
    context = payload["outputs"]["components-action"]["data"]["industrial"][
        "component_evidence_context"
    ]
    assert context["mask_artifact_ref"].endswith(".png")
    assert context["mask_artifact_sha256"].startswith("sha256:")

    def forbidden(*_args, **_kwargs):
        raise AssertionError("T4 evidence must not relabel a persisted mask")

    monkeypatch.setattr(cv2, "connectedComponentsWithStats", forbidden)
    session = build_component_evidence_session(
        run_id=payload["run_id"],
        action_id="components-action",
        industrial_payload=payload["outputs"]["components-action"]["data"][
            "industrial"
        ],
        source_image=source,
        component_mask=mask,
        intensity_source_image=intensity,
        execution_recipe=payload["execution_recipes"]["components-action"],
        canonical_source_ref="canvas-source",
        source_revision=7,
        context_revision=9,
    )
    report = _report(session)
    assert report.summary["status"] == "ready"
    assert report.summary["accepted_count"] == 1
    assert report.summary["rejected_count"] == 1
    assert report.provenance["derivation"].endswith("no_relabeling")
    source_spec = session.specs[0]
    assert session.materials[source_spec.artifact_ref].provenance[
        "component_evidence_role"
    ] == "component_stage_intensity"

    resolver = CanvasPresentationResolver(_Canonical())
    resolver.register_artifact_adapter(
        "default", lambda spec: session.materials.get(spec.artifact_ref)
    )
    frames = {}
    for spec in session.specs:
        frames[spec.presentation_id] = resolver.resolve(
            spec, frame_lookup=frames.get
        )
    assert all(
        frame.status is CanvasPresentationStatus.READY for frame in frames.values()
    )
    assert all(
        frame.sampleability is CanvasPresentationSampleability.NOT_SAMPLEABLE
        for frame in frames.values()
    )
    assert all(not frame.canvas_interaction_eligible for frame in frames.values())


def test_component_source_artifact_content_hash_mismatch_fails_closed(tmp_path):
    execution = _execution()
    store = IndustrialCvRunStore.at(tmp_path / "store", session_id="session")
    stored = store.persist(execution)
    payload = store.list_runs()[0]
    run_root = (store.layout.root / stored.run_ref).parent
    source_path = run_root / payload["inputs"][0]["artifact_ref"]
    source = cv2.imread(str(source_path), cv2.IMREAD_UNCHANGED)
    source[0, 0] = 255
    encoded, payload_bytes = cv2.imencode(".png", source)
    assert encoded
    source_path.write_bytes(payload_bytes.tobytes())

    restored, _mask, _intensity, diagnostics = load_component_evidence_images(
        payload,
        run_root=run_root,
        action_id="components-action",
    )
    assert restored is None
    assert any(
        item["code"] == "component_source_content_hash_mismatch"
        for item in diagnostics
    )


def test_component_mask_artifact_requires_persisted_sha256(tmp_path):
    execution = _execution()
    store = IndustrialCvRunStore.at(tmp_path / "store", session_id="session")
    stored = store.persist(execution)
    payload = deepcopy(store.list_runs()[0])
    run_root = (store.layout.root / stored.run_ref).parent
    context = payload["outputs"]["components-action"]["data"]["industrial"][
        "component_evidence_context"
    ]
    context.pop("mask_artifact_sha256")

    _source, mask, _intensity, diagnostics = load_component_evidence_images(
        payload,
        run_root=run_root,
        action_id="components-action",
    )

    assert mask is None
    assert any(
        item["code"] == "component_mask_artifact_hash_missing"
        for item in diagnostics
    )


def test_component_inspector_fails_closed_for_geometry_and_stale_revision():
    session = _session(_execution())
    spec = session.specs[0]
    evidence = dict(spec.provenance["component_evidence"])
    evidence["component_mask_size"] = [1, 1]
    supplied = {
        **dict(spec.provenance),
        "component_evidence": evidence,
        "_source_revision": 7,
        "_context_revision": 9,
        "_presentation_status": "ready",
    }
    inspector = ComponentEvidenceInspector(lambda _presentation_id: supplied)
    invalid = inspector(InspectionRequest(spec.presentation_id, 7, 9))
    assert invalid.summary["overlay_enabled"] is False
    assert component_evidence_overlay(invalid) == {}
    assert any(
        item["code"] == "component_evidence_mask_geometry_mismatch"
        for item in invalid.diagnostics
    )

    supplied["_source_revision"] = 8
    stale = inspector(InspectionRequest(spec.presentation_id, 7, 9))
    assert stale.summary["status"] == "stale"
    assert stale.summary["overlay_enabled"] is False


def test_component_inspector_rejects_stale_context_and_malformed_records():
    session = _session(_execution())
    spec = session.specs[0]
    evidence = deepcopy(dict(session.evidence))
    evidence["context"]["source_revision"] = 6
    supplied = {
        **dict(spec.provenance),
        "component_evidence": evidence,
        "_source_revision": 7,
        "_context_revision": 9,
        "_presentation_status": "ready",
    }
    inspector = ComponentEvidenceInspector(lambda _presentation_id: supplied)
    stale = inspector(InspectionRequest(spec.presentation_id, 7, 9))
    assert stale.summary["overlay_enabled"] is False
    assert any(
        item["code"] == "component_evidence_context_revision_stale"
        for item in stale.diagnostics
    )

    evidence["context"]["source_revision"] = 7
    evidence["records"][0]["bbox"]["width"] = 10_000
    malformed = inspector(InspectionRequest(spec.presentation_id, 7, 9))
    assert malformed.summary["overlay_enabled"] is False
    assert any(
        item["code"] == "component_evidence_record_geometry_invalid"
        for item in malformed.diagnostics
    )

    supplied["_source_revision"] = "broken"
    malformed_revision = inspector(InspectionRequest(spec.presentation_id, 7, 9))
    assert malformed_revision.summary["status"] == "stale"
    assert malformed_revision.diagnostics[0]["code"] == (
        "component_evidence_revision_stale"
    )

    supplied["_source_revision"] = 7
    evidence["context"] = []
    malformed_context = inspector(InspectionRequest(spec.presentation_id, 7, 9))
    assert malformed_context.summary["overlay_enabled"] is False
    assert any(
        item["code"] == "component_evidence_payload_malformed"
        for item in malformed_context.diagnostics
    )


def test_component_session_rejects_foreign_canvas_identity_or_revision():
    execution = _execution()
    run = execution.run.to_dict()
    industrial = run["outputs"]["components-action"]["data"]["industrial"]
    material = execution.evidence_materials["components-action"]
    common = {
        "run_id": run["run_id"],
        "action_id": "components-action",
        "industrial_payload": industrial,
        "source_image": _image(),
        "component_mask": material["component_mask"],
        "intensity_source_image": material["component_source_image"],
        "execution_recipe": run["execution_recipes"]["components-action"],
        "source_revision": 7,
        "context_revision": 9,
    }
    with pytest.raises(ValueError, match="source identity"):
        build_component_evidence_session(
            canonical_source_ref="foreign-source", **common
        )
    with pytest.raises(ValueError, match="source revision"):
        build_component_evidence_session(
            canonical_source_ref="canvas-source",
            **{**common, "source_revision": 8},
        )


def test_component_intensity_geometry_mismatch_uses_explicit_canonical_fallback():
    execution = _execution()
    run = execution.run.to_dict()
    industrial = run["outputs"]["components-action"]["data"]["industrial"]
    material = execution.evidence_materials["components-action"]
    session = build_component_evidence_session(
        run_id=run["run_id"],
        action_id="components-action",
        industrial_payload=industrial,
        source_image=_image(),
        component_mask=material["component_mask"],
        intensity_source_image=np.zeros((2, 2), np.uint8),
        execution_recipe=run["execution_recipes"]["components-action"],
        canonical_source_ref="canvas-source",
        source_revision=7,
        context_revision=9,
    )
    report = _report(session)
    assert report.summary["intensity_available"] is False
    assert any(
        item["code"] == "component_intensity_geometry_mismatch"
        for item in report.diagnostics
    )
    source_spec = session.specs[0]
    assert session.materials[source_spec.artifact_ref].provenance[
        "component_evidence_role"
    ] == "canonical_source_fallback"


def test_component_roi_mapping_projects_evidence_to_canonical_source():
    execution = _execution(with_roi=True)
    run = execution.run.to_dict()
    industrial = run["outputs"]["components-action"]["data"]["industrial"]
    context = industrial["component_evidence_context"]
    assert context["mask_size"] == [30, 30]
    assert context["canonical_size"] == [64, 48]
    assert context["current_to_canonical_matrix"] == [
        [1.0, 0.0, 4.0],
        [0.0, 1.0, 5.0],
        [0.0, 0.0, 1.0],
    ]
    material = execution.evidence_materials["components-action"]
    session = build_component_evidence_session(
        run_id=run["run_id"],
        action_id="components-action",
        industrial_payload=industrial,
        source_image=_image(),
        component_mask=material["component_mask"],
        intensity_source_image=material["component_source_image"],
        execution_recipe=run["execution_recipes"]["components-action"],
        canonical_source_ref="canvas-source",
        source_revision=7,
        context_revision=9,
    )
    overlay = component_evidence_overlay(_report(session))
    accepted = next(item for item in overlay["regions"] if item["accepted"])
    assert accepted["x"] == 6.0
    assert accepted["y"] == 8.0


def test_component_selection_table_sort_filter_and_canvas_click_are_id_stable(qtbot):
    report = _report(_session(_execution()))
    rows = report.summary["component_rows"]
    model = ComponentEvidenceSelectionModel(rows)
    model.sort("area_px2", reverse=True)
    assert model.select("cc_label_2")
    model.set_filter("accepted")
    assert model.selected_evidence_id == "cc_label_2"
    model.set_filter("all")
    overlay = component_evidence_overlay(
        report, selected_evidence_id=model.selected_evidence_id
    )
    rejected = next(
        item for item in overlay["regions"] if item["evidence_id"] == "cc_label_2"
    )
    selected = model.select_overlay_point(
        (rejected["x"] + 0.5, rejected["y"] + 0.5), overlay
    )
    assert selected == "cc_label_2"

    widget = CompareEvidenceWidget()
    qtbot.addWidget(widget)
    widget.set_report(report)
    widget.component_table.sortItems(2)
    assert widget.select_component("cc_label_2")
    assert widget.selected_component_evidence_id() == "cc_label_2"
    widget.component_filter.setCurrentIndex(
        widget.component_filter.findData("accepted")
    )
    assert widget.selected_component_evidence_id() == "cc_label_2"
    assert widget.component_table.rowCount() == 1

    view = CanvasWidgetView()
    qtbot.addWidget(view)
    view.resize(100, 80)
    view.set_projection_identity("evidence", read_only=True)
    view.apply_shared_overlay("component_evidence", overlay)
    clicked = []
    view.component_evidence_overlay_clicked.connect(
        lambda evidence_id, _payload: clicked.append(evidence_id)
    )
    accepted = next(item for item in overlay["regions"] if item["accepted"])
    qtbot.mouseClick(
        view,
        Qt.MouseButton.LeftButton,
        pos=QPoint(int(accepted["x"] + 1), int(accepted["y"] + 1)),
    )
    assert clicked == [accepted["evidence_id"]]


def test_component_table_sorts_descriptor_columns_numerically(qtbot):
    widget = CompareEvidenceWidget()
    qtbot.addWidget(widget)
    rows = []
    for evidence_id, orientation in (("cc_label_10", 10.0), ("cc_label_2", 2.0)):
        rows.append(
            {
                "accepted": True,
                "evidence_id": evidence_id,
                "component_id": evidence_id,
                "area_px2": int(orientation),
                "bbox": {"x": 0, "y": 0, "width": 1, "height": 1},
                "centroid": {"x": 0.0, "y": 0.0},
                "orientation_deg": orientation,
                "eccentricity": orientation / 100.0,
                "solidity": 1.0,
                "mean_intensity": orientation,
                "touches_border": False,
                "reject_reason": "",
            }
        )
    widget.set_report(
        {
            "plugin_id": "industrial.components",
            "summary": {
                "component_rows": rows,
                "intensity_available": True,
            },
        }
    )
    widget.component_table.sortItems(5, Qt.SortOrder.AscendingOrder)
    first = widget.component_table.item(0, 0)
    assert first.data(Qt.ItemDataRole.UserRole) == "cc_label_2"


def test_evidence_console_retranslate_preserves_semantic_selection(
    qtbot,
    monkeypatch,
):
    widget = CompareEvidenceWidget()
    qtbot.addWidget(widget)
    widget.set_presentations(
        (("presentation-a", "First"), ("presentation-b", "Second")),
        selected_id="presentation-b",
        peer_id="presentation-a",
    )
    widget.set_report(_report(_session(_execution())))
    widget.component_filter.setCurrentIndex(
        widget.component_filter.findData("rejected")
    )
    assert widget.select_component("cc_label_2")
    widget.tabs.setCurrentWidget(widget.component_tab)
    selection_events = []
    widget.component_selected.connect(selection_events.append)

    monkeypatch.setattr(widget, "tr", lambda text: f"translated:{text}")
    widget.retranslate_ui()

    assert widget.presentation_selector.currentData() == "presentation-b"
    assert widget.peer_selector.currentData() == "presentation-a"
    assert widget.component_filter.currentData() == "rejected"
    assert widget.selected_component_evidence_id() == "cc_label_2"
    assert widget.tabs.currentWidget() is widget.component_tab
    assert widget.presentation_label.text() == "translated:A:"
    assert widget.fit_button.toolTip() == (
        "translated:Вписать изображения во все представления"
    )
    assert widget.tabs.tabText(widget.tabs.indexOf(widget.summary_view)) == (
        "translated:Сводка"
    )
    assert widget.tabs.tabText(widget.tabs.indexOf(widget.component_tab)) == (
        "translated:Компоненты"
    )
    assert widget.component_filter.currentText() == "translated:Отклонённые"
    assert widget.component_table.horizontalHeaderItem(0).text() == (
        "translated:Состояние"
    )
    assert widget.component_table.item(0, 0).text() == "translated:Отклонён"
    assert widget.component_table.item(0, 9).text() in {
        "translated:Да",
        "translated:Нет",
    }
    assert selection_events == []


def test_pair_console_keeps_component_report_bound_to_its_own_presentation(qtbot):
    widget = CompareEvidenceWidget()
    qtbot.addWidget(widget)
    widget.set_pair_reports(
        {
            "plugin_id": "canvas.presentation",
            "presentation_id": "side-a",
            "summary": {"status": "ready"},
        },
        {
            "plugin_id": "industrial.components",
            "presentation_id": "side-b-components",
            "summary": {
                "status": "ready",
                "component_rows": [],
                "intensity_available": False,
            },
        },
    )

    assert widget.component_presentation_id() == "side-b-components"


def test_open_component_session_registers_read_only_presentations():
    session = _session(_execution())

    class _Controller:
        def __init__(self):
            self.specs = {}
            self.materials = {}

        def spec(self, presentation_id):
            return self.specs.get(presentation_id)

        def register(self, spec):
            self.specs[spec.presentation_id] = spec

        def update(self, spec):
            self.specs[spec.presentation_id] = spec

        def register_artifact_material(self, artifact_ref, material):
            self.materials[artifact_ref] = material

    controller = _Controller()
    opened = {}

    def open_comparison(presentations, **options):
        opened["ids"] = tuple(item.presentation_id for item in presentations)
        opened["options"] = options
        return opened["ids"]

    ids = open_component_evidence_session(
        session,
        presentation_controller=controller,
        open_canvas_comparison=open_comparison,
    )
    assert ids == session.primary_presentation_ids
    assert opened["options"] == {
        "layout": "split_vertical",
        "evidence_plugin_id": "industrial.components",
    }
    assert set(controller.materials) == set(session.materials)


def test_open_component_session_uses_atomic_application_comparison_contract():
    session = _session(_execution())

    class _Controller:
        def __init__(self):
            self.mutations = []

        def register_artifact_material(self, *_args, **_kwargs):
            self.mutations.append("material")

        def spec(self, _presentation_id):
            return None

        def register(self, _spec):
            self.mutations.append("descriptor")

    class _AtomicComparison:
        supports_atomic_artifact_materials = True

        def __init__(self):
            self.presentations = ()
            self.options = {}

        def open(self, presentations, **options):
            self.presentations = tuple(presentations)
            self.options = options
            return tuple(item.presentation_id for item in presentations)

    controller = _Controller()
    comparison = _AtomicComparison()

    ids = open_component_evidence_session(
        session,
        presentation_controller=controller,
        open_canvas_comparison=comparison.open,
    )

    assert ids == session.primary_presentation_ids
    assert controller.mutations == []
    assert comparison.options["artifact_materials"] is session.materials
    assert comparison.options["registry_presentations"] == session.specs
    assert comparison.options["replace_existing"] is True


def test_industrial_workspace_launcher_opens_runtime_component_materials():
    execution = _execution()

    class _Controller:
        SOURCE_PRESENTATION_ID = "source"

        def __init__(self):
            self.specs = {
                "source": CanvasPresentationSpec(
                    presentation_id="source",
                    kind=CanvasPresentationKind.SOURCE,
                    label="Source",
                    canonical_source_ref="canvas-source",
                    source_revision=7,
                    context_revision=9,
                )
            }
            self.materials = {}

        def spec(self, presentation_id):
            return self.specs.get(presentation_id)

        def register(self, spec):
            self.specs[spec.presentation_id] = spec

        def update(self, spec):
            self.specs[spec.presentation_id] = spec

        def register_artifact_material(self, artifact_ref, material):
            self.materials[artifact_ref] = material

    controller = _Controller()
    opened = {}

    def open_comparison(presentations, **options):
        opened["ids"] = tuple(item.presentation_id for item in presentations)
        opened["options"] = options
        return opened["ids"]

    main_window = SimpleNamespace(
        canvas_presentation_controller=controller,
        open_canvas_comparison=open_comparison,
    )
    panel = SimpleNamespace(
        industrial_cv_run=execution.run.to_dict(),
        industrial_cv_run_result=execution,
        mw=main_window,
    )
    ids = open_industrial_component_evidence(panel)
    assert len(ids) == 2
    assert opened["options"]["evidence_plugin_id"] == "industrial.components"
    assert len(controller.materials) == 2
