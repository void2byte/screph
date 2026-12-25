from __future__ import annotations

from types import SimpleNamespace
import hashlib

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.industrial.domain.inputs import (
    IndustrialFrameInput,
    IndustrialInputBundle,
)
from screen_selector.cv.industrial.runtime_resources import (
    INDUSTRIAL_RUNTIME_RESOURCES_KEY,
    IndustrialRuntimeResources,
)
from screen_selector.cv.inspection.contracts import InspectionRequest
from screen_selector.cv.inspection.registration import RegistrationEvidenceInspector
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import (
    analyze_method_flow_runtime,
    run_method_flow_on_frame_traced,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
)
from screen_selector.cv.pipeline.method_graph_ui.payload_inspector import (
    build_edge_payload_text,
)
from screen_selector.selector.application.canvas.presentations.resolver import (CanvasPresentationResolver)
from screen_selector.selector.application.registration_evidence import (
    RegistrationEvidenceMaterialError,
    build_registration_evidence_session,
    load_registration_evidence_images,
    open_registration_evidence_session,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSampleability,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.image_inspection.compare_evidence_widget import (
    CompareEvidenceWidget,
)
from tests.cv_fixtures.affine_sequences import make_affine_fixture


class _Canonical(QObject):
    def __init__(self, width: int, height: int):
        super().__init__()
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        image.fill(QColor(30, 40, 50))
        self.image_source = CanvasImageSource.from_qimage(
            image, source_ref="registration-canvas"
        )
        self.source_revision = 7
        self.context_revision = 9


def _transform(*, valid=True):
    return FrameTransform2D(
        matrix=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        model="translation",
        direction="source_to_target",
        source_space="industrial_current_px",
        target_space="industrial_reference_px",
        source_frame_ref={"source_ref": "current"},
        target_frame_ref={"source_ref": "golden"},
        source_size=(16, 12),
        target_size=(16, 12),
        valid=valid,
        overlap_ratio=1.0 if valid else None,
        residual=0.0 if valid else None,
        issues=() if valid else ({"code": "registration_non_converged"},),
    )


def _run_payload(current, reference, *, valid=True):
    current_input = IndustrialFrameInput("current", current)
    reference_input = IndustrialFrameInput("golden", reference)
    transform = _transform(valid=valid)
    return {
        "run_id": "registration-run",
        "inputs": [current_input.provenance(), reference_input.provenance()],
        "outputs": {
            "registration-action": {
                "source": current_input.provenance(),
                "data": {
                    "industrial": {
                        "registration": {
                            "status": "accepted" if valid else "rejected",
                            "reference_ref": "golden",
                            "reference_hash": reference_input.content_hash,
                            "frame_transform_2d": transform.to_data(),
                            "motion_model": "translation",
                            "initializer": "phase_translation",
                            "correlation": 0.99 if valid else None,
                            "overlap_ratio": 1.0 if valid else None,
                            "residual": {"mean_abs": 0.0},
                            "mask_role": "registration_valid_overlap",
                            "issue_code": "" if valid else "registration_non_converged",
                            "issue_message": "" if valid else "ECC did not converge.",
                            "effective_params": {"epsilon": 1e-6},
                        }
                    }
                },
            }
        },
    }


def test_registration_evidence_uses_persisted_transform_and_artifacts_without_ecc(
    monkeypatch,
):
    current = np.full((12, 16, 3), (20, 40, 80), dtype=np.uint8)
    reference = current.copy()
    run = _run_payload(current, reference)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("evidence must not run ECC")

    monkeypatch.setattr(
        "vision.cv_algorithms.registration.register_image_2d", forbidden
    )
    session = build_registration_evidence_session(
        run,
        input_images={"current": current, "golden": reference},
        aligned_image=current,
        action_id="registration-action",
        canonical_source_ref="registration-canvas",
        source_revision=7,
        context_revision=9,
    )
    aligned_spec = next(
        spec
        for spec in session.specs
        if spec.provenance.get("registration_role") == "aligned"
    )
    inspector = RegistrationEvidenceInspector(
        lambda _presentation_id: dict(aligned_spec.provenance)
    )
    report = inspector(InspectionRequest(aligned_spec.presentation_id, 7, 9))
    assert report.summary["status"] == "accepted"
    assert report.summary["direction"] == "source_to_target"
    assert set(report.summary["available_views"]) >= {
        "checkerboard",
        "signed_diff",
        "absolute_diff",
        "valid_overlap",
    }
    assert report.provenance["derivation"].endswith("no_ecc")

    resolver = CanvasPresentationResolver(_Canonical(16, 12))
    resolver.register_artifact_adapter(
        "default", lambda spec: session.materials.get(spec.artifact_ref)
    )
    frames = {}
    for spec in session.specs:
        frames[spec.presentation_id] = resolver.resolve(
            spec, frame_lookup=frames.get
        )
    aligned_frame = frames[aligned_spec.presentation_id]
    assert aligned_frame.status is CanvasPresentationStatus.READY
    assert aligned_frame.sampleability is CanvasPresentationSampleability.NOT_SAMPLEABLE
    assert aligned_frame.canvas_interaction_eligible is False
    pair_frames = [
        frames[spec.presentation_id]
        for spec in session.specs
        if spec.kind is CanvasPresentationKind.PAIR_COMPOSITE
    ]
    assert len(pair_frames) == 6
    assert all(frame.status is CanvasPresentationStatus.READY for frame in pair_frames)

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

    ids = open_registration_evidence_session(
        session,
        presentation_controller=controller,
        open_canvas_comparison=open_comparison,
    )
    assert ids[:2] == session.primary_presentation_ids
    assert opened["options"]["layout"] == "split_vertical"
    assert set(controller.materials) == set(session.materials)


def test_rejected_registration_disables_mapped_comparison_views():
    current = np.full((12, 16), 100, dtype=np.uint8)
    reference = current.copy()
    session = build_registration_evidence_session(
        _run_payload(current, reference, valid=False),
        input_images={"current": current, "golden": reference},
        action_id="registration-action",
        source_revision=1,
        context_revision=2,
    )
    spec = session.specs[0]
    report = RegistrationEvidenceInspector(
        lambda _presentation_id: dict(spec.provenance)
    )(InspectionRequest(spec.presentation_id, 1, 2))
    assert report.summary["status"] == "rejected"
    assert "absolute_diff" in report.summary["disabled_views"]
    assert not any(
        item.kind is CanvasPresentationKind.PAIR_COMPOSITE for item in session.specs
    )
    assert any(
        item["code"] == "registration_non_converged"
        for item in report.diagnostics
    )
    stale = RegistrationEvidenceInspector(
        lambda _presentation_id: {
            **dict(spec.provenance),
            "_source_revision": 99,
            "_context_revision": 2,
        }
    )(InspectionRequest(spec.presentation_id, 1, 2))
    assert stale.summary["status"] == "stale"
    assert stale.diagnostics[0]["code"] == "registration_evidence_revision_stale"

    malformed = RegistrationEvidenceInspector(
        lambda _presentation_id: {
            **dict(spec.provenance),
            "_source_revision": "not-a-revision",
        }
    )(InspectionRequest(spec.presentation_id, 1, 2))
    assert malformed.summary["status"] == "stale"
    assert malformed.diagnostics[0]["code"] == "registration_evidence_revision_stale"


def test_registration_evidence_fails_closed_for_stale_reference_or_aligned_artifact(
    tmp_path,
):
    current = np.full((12, 16), 100, dtype=np.uint8)
    reference = np.full((12, 16), 120, dtype=np.uint8)
    run = _run_payload(current, reference)
    stale_reference = reference.copy()
    stale_reference[0, 0] = 121
    with pytest.raises(RegistrationEvidenceMaterialError) as caught:
        build_registration_evidence_session(
            run,
            input_images={"current": current, "golden": stale_reference},
            aligned_image=current,
            action_id="registration-action",
        )
    assert caught.value.code == "registration_input_hash_mismatch"

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    assert cv2.imwrite(str(artifacts / "current.png"), current)
    assert cv2.imwrite(str(artifacts / "golden.png"), reference)
    assert cv2.imwrite(str(artifacts / "aligned.png"), current)
    content = (artifacts / "aligned.png").read_bytes()
    persisted = _run_payload(current, reference)
    for item in persisted["inputs"]:
        item["artifact_ref"] = f"artifacts/{item['source_ref']}.png"
    registration = persisted["outputs"]["registration-action"]["data"][
        "industrial"
    ]["registration"]
    registration["aligned_artifact_ref"] = "artifacts/aligned.png"
    registration["aligned_artifact_sha256"] = (
        f"sha256:{hashlib.sha256(content).hexdigest()}"
    )
    (artifacts / "aligned.png").write_bytes(content + b"tampered")
    with pytest.raises(RegistrationEvidenceMaterialError) as caught:
        load_registration_evidence_images(
            persisted,
            run_root=tmp_path,
            action_id="registration-action",
        )
    assert caught.value.code == "registration_aligned_artifact_hash_mismatch"


def test_transform_2d_flows_through_industrial_graph_and_payload_inspector():
    fixture = make_affine_fixture(model="translation", tx=3.0, ty=-2.0)
    bundle = IndustrialInputBundle.from_frames(
        {"current": fixture.target_image, "golden": fixture.source_image}
    )
    frame = CVFrame.from_roi_image(fixture.target_image)
    frame.data[INDUSTRIAL_RUNTIME_RESOURCES_KEY] = (
        IndustrialRuntimeResources.from_bundle(bundle)
    )
    frame.data["industrial"] = {
        "action_id": "graph-registration",
        "source": bundle.get("current").provenance(),
    }
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="result"),
        nodes=[
            build_graph_node("source_image", node_id="source", cv_mode="industrial"),
            build_graph_node(
                "align_reference_ecc",
                node_id="align",
                cv_mode="industrial",
                params={"reference_ref": "golden", "max_translation_px": 12.0},
            ),
            build_graph_node("result_output", node_id="result", cv_mode="industrial"),
        ],
        edges=[
            new_graph_edge("source", "image", "align", "image"),
            new_graph_edge("align", "image", "result", "image"),
            new_graph_edge(
                "align", "transform", "result", "transform", edge_id="transform-edge"
            ),
        ],
        cv_mode="industrial",
    )
    support = analyze_method_flow_runtime(graph, frame=frame)
    assert support.executable, support.issues
    result, trace = run_method_flow_on_frame_traced(frame, graph)
    transform = result.data["frame_transform_2d"]
    assert transform["valid"] is True
    assert transform["direction"] == "source_to_target"
    panel = SimpleNamespace(
        _pipeline_frame=result,
        _pipeline_step_previews=trace,
    )
    text = build_edge_payload_text(panel, "transform-edge")
    assert "transform_2d" in text
    assert "source_to_target" in text
    assert "matrix" in text


def test_evidence_console_flicker_emits_alternating_comparison_phases(qtbot):
    widget = CompareEvidenceWidget()
    qtbot.addWidget(widget)
    phases = []
    widget.comparison_amount_requested.connect(phases.append)
    widget.flicker_button.setChecked(True)
    widget._advance_flicker()
    widget.flicker_button.setChecked(False)
    assert phases[:2] == [1.0, 0.0]
    assert phases[-1] == 0.0


def test_evidence_console_does_not_duplicate_workspace_layout_controls(qtbot):
    widget = CompareEvidenceWidget()
    qtbot.addWidget(widget)

    button_texts = {
        button.text()
        for button in widget.findChildren(type(widget.fit_button))
    }

    assert {"1", "A|B", "A/B", "2×2", "Поменять A/B"}.isdisjoint(
        button_texts
    )
    assert not hasattr(widget, "swap_button")
