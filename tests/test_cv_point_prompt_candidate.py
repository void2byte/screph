from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QWidget

from screen_selector.cv.point_prompt_candidate import PointPromptCandidateController
from screen_selector.cv.point_prompt_contracts import (
    POINT_PROMPT_AUTO_HEURISTIC_VERSION,
    PointPromptCandidate,
    PointPromptCandidateRequest,
    PointPromptIssueCode,
    PointPromptPolicyAction,
    evaluate_point_prompt_policy,
    canonical_point_prompt_json,
    is_exact_point_prompt_snapshot,
)
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.mode_markup_store import mode_markup_store_for_panel
from screen_selector.cv.point_prompt_settings import (
    PointPromptScope,
    PointPromptSettings,
    save_point_prompt_settings_for_panel,
)
from screen_selector.cv.region_correction import (
    RegionCorrectionError,
    RegionCorrectionIssueCode,
    RegionCorrectionOperation,
)
from screen_selector.selector.application.selector_mode import selector_mode_profile
from screen_selector.selector.ui.canvas.interaction.events import (handle_mouse_press)
from screen_selector.shared.enums import InteractionMode


_APP = QApplication.instance() or QApplication([])


class _Settings:
    def __init__(self, root=None):
        self.root = root
        self.saved = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.root if key == "cv.point_prompt" and self.root is not None else default
        if expected_type is not None and not isinstance(value, expected_type):
            return default
        return value

    def set_setting(self, key, value):
        self.saved[key] = value
        return True


class _PointPromptTestUI:
    def __init__(self, panel):
        self.panel = panel

    def set_status(self, message):
        self.panel.metrics_label.setText(str(message or ""))

    def render_rgb_preview(self, _rgb):
        return None

    def render_image_preview(self, _image):
        return None

    def refresh_correction_ui(self):
        return None


def _unexpected_apply_request(*_args, **_kwargs):
    raise AssertionError("Correction tests must not capture a CV apply request.")


def test_point_prompt_settings_are_strict_and_have_no_roi_retry_fields():
    settings = PointPromptSettings.load(
        _Settings(
            {
                "enabled": True,
                "auto_method": False,
                "method_id": "Point-Region-Grow",
                "scope": "active_roi",
            }
        )
    )
    assert settings.scope is PointPromptScope.ACTIVE_ROI
    assert not hasattr(settings, "roi_size")
    assert not hasattr(settings, "roi_max_size")

    with pytest.raises(ValueError, match="keys are invalid"):
        PointPromptSettings.from_payload(
            {
                "enabled": True,
                "auto_method": True,
                "method_id": "Point-Region-Grow",
                "scope": "full_source",
                "roi_max_size": 240,
            }
        )


def test_point_prompt_settings_save_only_new_contract():
    manager = _Settings()
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))
    save_point_prompt_settings_for_panel(
        panel,
        PointPromptSettings(enabled=True, scope=PointPromptScope.ACTIVE_OBJECT),
    )
    assert manager.saved == {
        "cv.point_prompt.enabled": True,
        "cv.point_prompt.auto_method": True,
        "cv.point_prompt.method_id": "Point-Region-Grow",
        "cv.point_prompt.scope": "active_object",
    }


def test_point_prompt_request_and_candidate_are_immutable_and_digest_bound():
    request = PointPromptCandidateRequest(
        scope=PointPromptScope.FULL_SOURCE,
        canvas_point=(12, 13),
        local_point=(12, 13),
        method_id="Point-Region-Grow",
        params_revision="a" * 64,
        input_token={"canonical_source_ref": "source", "source_revision": 2},
        input_rect=(0, 0, 40, 30),
        auto_decision={
            "automatic": True,
            "heuristic_version": POINT_PROMPT_AUTO_HEURISTIC_VERSION,
            "selected_method_id": "Point-Region-Grow",
        },
        request_id="request_1",
    )
    mask = np.zeros((30, 40), np.uint8)
    mask[5:12, 7:19] = 255
    candidate = PointPromptCandidate.create(request, mask, {"mask_pixels": 84})

    assert candidate.width == 40
    assert candidate.height == 30
    assert len(candidate.mask_sha256) == 64
    assert len(candidate.candidate_digest) == 64
    with pytest.raises(TypeError):
        request.input_token["source_revision"] = 3


def test_point_prompt_contract_and_controller_keep_qt_in_panel_adapter():
    project_root = Path(__file__).resolve().parents[1]
    contracts_source = (
        project_root / "screen_selector" / "cv" / "point_prompt_contracts.py"
    ).read_text(encoding="utf-8")
    controller_source = (
        project_root / "screen_selector" / "cv" / "point_prompt_candidate.py"
    ).read_text(encoding="utf-8")

    assert "PySide6" not in contracts_source
    assert "PySide6" not in controller_source
    assert "screen_selector.cv.panel.apply_handler" not in controller_source
    assert "_capture_apply_request" not in controller_source


def test_point_prompt_policy_uses_existing_capabilities_and_mask_contract():
    general = selector_mode_profile("general")
    allowed = evaluate_point_prompt_policy(
        profile=general,
        action=PointPromptPolicyAction.VECTOR_APPLY,
        provider_available=True,
        provider_ready=True,
        provider_supports_point=True,
        provider_outputs=("mask", "contours"),
        exact_source=True,
    )
    assert allowed.allowed is True

    blocked = evaluate_point_prompt_policy(
        profile=selector_mode_profile("ground_robotics"),
        action=PointPromptPolicyAction.CANDIDATE,
        provider_available=True,
        provider_ready=True,
        provider_supports_point=True,
        provider_outputs=("mask",),
        exact_source=True,
    )
    assert blocked.allowed is False
    assert blocked.issue.code is PointPromptIssueCode.CAPABILITY_BLOCKED

    wrong_output = evaluate_point_prompt_policy(
        profile=general,
        action=PointPromptPolicyAction.CORRECTION,
        provider_available=True,
        provider_ready=True,
        provider_supports_point=True,
        provider_outputs=("elements",),
        exact_source=True,
    )
    assert wrong_output.issue.code is PointPromptIssueCode.PROVIDER_OUTPUT_UNSUPPORTED


def test_armed_point_prompt_preflight_consumes_click_before_selection_or_marquee():
    events = []
    canvas_point = SimpleNamespace(x=lambda: 23.0, y=lambda: 17.0)
    view = SimpleNamespace(
        map_widget_to_canvas=lambda _position: canvas_point,
        layer_locked=lambda _layer: False,
        layer_visible=lambda layer: layer == "cv",
    )
    cv_panel = SimpleNamespace(
        handle_armed_point_prompt_click=lambda x, y: (
            events.append(("point_prompt", x, y)) or True
        )
    )
    controller = SimpleNamespace(
        view=view,
        mode=InteractionMode.SELECT,
        main_window_logic=SimpleNamespace(cv_panel=cv_panel),
        update_view=lambda: events.append(("update",)),
        begin_object_marquee=lambda *_args: events.append(("marquee",)) or True,
        edge_controller=SimpleNamespace(relation_pending=False),
        feature_controller=SimpleNamespace(
            handle_mouse_press=lambda *_args: events.append(("feature",)) or True
        ),
    )
    event = SimpleNamespace(
        position=lambda: object(),
        button=lambda: Qt.MouseButton.LeftButton,
        modifiers=lambda: Qt.KeyboardModifier.NoModifier,
    )

    handle_mouse_press(controller, event)

    assert events == [("point_prompt", 23, 17), ("update",)]


def _exact_snapshot(*, source_revision=1, pane_id="primary"):
    roi_token = {
        "schema_version": "canvas-roi-input.v1",
        "canonical_source_ref": "source://image",
        "source_revision": source_revision,
        "context_revision": 2,
        "pane_id": pane_id,
        "presentation_id": "source-presentation",
        "presentation_kind": "source",
        "material_revision": 3,
        "applied_pipeline_revision": 4,
        "execution_recipe_hash": "recipe",
        "material_kind": "source",
        "pixel_format": "bgr8",
        "geometry": [640, 480],
        "material_space": "screenshot_raw_px",
        "mapping_ref": "identity",
    }
    return CVPanelInputSnapshot(
        image=np.zeros((24, 32, 3), np.uint8),
        rect=(100.0, 200.0, 32.0, 24.0),
        canonical_source_ref="source://image",
        source_revision=source_revision,
        context_revision=2,
        presentation_id="source-presentation",
        material_revision=3,
        applied_pipeline_revision=4,
        pane_id=pane_id,
        roi_input_token=roi_token,
        scope_token={"scope": "full_source"},
    )


def _point_prompt_candidate(snapshot):
    request = PointPromptCandidateRequest(
        scope=PointPromptScope.FULL_SOURCE,
        canvas_point=(105.0, 205.0),
        local_point=(5.0, 5.0),
        method_id="Point-Region-Grow",
        params_revision="a" * 64,
        input_token={
            "canonical_source_ref": snapshot.canonical_source_ref,
            "source_revision": snapshot.source_revision,
            "context_revision": snapshot.context_revision,
            "presentation_id": snapshot.presentation_id,
            "material_revision": snapshot.material_revision,
            "applied_pipeline_revision": snapshot.applied_pipeline_revision,
            "pane_id": snapshot.pane_id,
            "rect": list(snapshot.rect),
            "roi_input_token": dict(snapshot.roi_input_token),
            "scope_token": dict(snapshot.scope_token),
        },
        input_rect=snapshot.rect,
        request_id="request_vertical",
    )
    mask = np.zeros((24, 32), np.uint8)
    mask[3:11, 3:12] = 255
    mask[14:22, 20:30] = 255
    return PointPromptCandidate.create(request, mask)


class _PointPromptCanvas:
    def __init__(self):
        self.mode_revision = 7
        self.features_map = {}
        self.events = []

    @contextmanager
    def canonical_markup_apply_transaction(self):
        self.events.append("begin")
        yield
        self.events.append("commit")

    def add_feature(self, feature):
        self.features_map[feature.id] = feature
        self.events.append(f"add:{feature.id}")

    def remove_feature(self, feature_id):
        self.features_map.pop(feature_id, None)


class _SnapshotInputPort:
    def __init__(self, snapshot):
        self.snapshot = snapshot

    def capture_full_image(self, _panel):
        return self.snapshot


def _correction_controller(tmp_path):
    panel = QWidget()
    panel.metrics_label = QLabel(panel)
    panel.preview = QLabel(panel)
    panel.preview.resize(320, 240)
    panel.session_id_edit = QLineEdit("point_prompt_review", panel)
    panel.general_image_cv_store_root = tmp_path / "mode_review"
    panel.general_image_cv_session_id = "point_prompt_review"
    canvas = _PointPromptCanvas()
    snapshot_port = _SnapshotInputPort(_exact_snapshot())
    panel.context_ports = SimpleNamespace(input=snapshot_port)
    panel.mw = SimpleNamespace(
        settings_manager=_Settings(),
        canvas_controller=canvas,
    )
    controller = PointPromptCandidateController(
        panel,
        ui_adapter=_PointPromptTestUI(panel),
        apply_request_capture=_unexpected_apply_request,
    )
    controller.current_candidate = _point_prompt_candidate(snapshot_port.snapshot)
    return controller, panel, canvas, snapshot_port


def test_successful_point_prompt_job_publishes_the_matching_candidate(tmp_path, qtbot):
    from runtime.qt_jobs import JobRequest, JobResult, JobStatus
    from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
    from screen_selector.cv.methods.core.types import CVFrame

    controller, panel, _canvas, _snapshot_port = _correction_controller(tmp_path)
    qtbot.addWidget(panel)
    request = controller.current_candidate.request
    published = []
    panel.context_ports.result = SimpleNamespace(publish=published.append)
    mask = np.zeros((24, 32), np.uint8)
    mask[1:4, 2:7] = 255
    worker = CVApplyWorkerResult(
        request=SimpleNamespace(point_prompt_request_json=canonical_point_prompt_json(request.to_dict())),
        frame=CVFrame(mask=mask),
    )
    controller.current_candidate = None
    controller._pending_request = request

    controller._on_finished(request, JobResult(
        request=JobRequest("job", "point_prompt", 1, "source", 0.0, None),
        status=JobStatus.SUCCEEDED,
        value=worker,
    ))

    assert controller._pending_request is None
    assert controller.current_candidate is panel.point_prompt_candidate
    assert controller.current_candidate.request == request
    assert controller.current_candidate.mask_sha256 == PointPromptCandidate.create(request, mask).mask_sha256
    assert published == [worker]


def test_point_prompt_exact_input_rejects_raw_pixmap_snapshot_without_roi_token():
    raw_snapshot = CVPanelInputSnapshot(
        image=np.zeros((8, 9, 3), np.uint8),
        rect=(0.0, 0.0, 9.0, 8.0),
        canonical_source_ref="source://raw-pixmap",
        source_revision=1,
        context_revision=1,
    )

    assert is_exact_point_prompt_snapshot(raw_snapshot) is False
    assert is_exact_point_prompt_snapshot(_exact_snapshot()) is True


def test_point_prompt_correction_vertical_publishes_geometry_and_applies_once(
    tmp_path,
):
    controller, panel, canvas, _snapshot_port = _correction_controller(tmp_path)

    controller.begin_mode_review_correction()
    assert controller.apply_correction_brush(
        [(12.0, 7.0)],
        radius=2,
        operation=RegionCorrectionOperation.ADD,
    )
    plan = controller.prepare_vectorization_preview(simplify_epsilon=1.0)
    assert len(plan.candidates) == 2
    published, artifact, stored = controller.publish_mode_review_correction()
    store = mode_markup_store_for_panel(panel, type_catalog_id="general_image")
    vector_package = store.read_markup_refs(source_id=stored.source_id)

    assert published.region_correction == artifact
    assert artifact.base_candidate_digest == controller.current_candidate.candidate_digest
    assert (store.root / artifact.corrected_artifact_ref).is_file()
    assert len(vector_package.refs) == 2
    assert all(ref.geometry["schema_version"] == "screph.geometry.v1" for ref in vector_package.refs)
    assert all(not ref.source_artifact_ref for ref in vector_package.refs)

    selected = tuple(ref.markup_candidate_id for ref in vector_package.refs)
    applied = controller.apply_selected_vector_candidates(selected)

    assert len(applied) == 2
    assert canvas.events[0] == "begin"
    assert canvas.events[-1] == "commit"
    assert sum(event.startswith("add:") for event in canvas.events) == 2
    assert len(canvas.features_map) == 2
    assert artifact.corrected_artifact_ref not in repr(canvas.features_map)
    assert len(store.list_review_decisions()) == 3
    assert controller.correction_session is None


@pytest.mark.parametrize("change", ("source", "pane", "mode"))
def test_point_prompt_correction_rejects_context_change_before_edit(
    tmp_path,
    change,
):
    controller, _panel, canvas, snapshot_port = _correction_controller(tmp_path)
    controller.begin_mode_review_correction()
    if change == "source":
        snapshot_port.snapshot = _exact_snapshot(source_revision=2)
    elif change == "pane":
        snapshot_port.snapshot = _exact_snapshot(pane_id="secondary")
    else:
        canvas.mode_revision += 1

    with pytest.raises(RegionCorrectionError) as captured:
        controller.apply_correction_brush(
            [(4.0, 4.0)],
            radius=2,
            operation=RegionCorrectionOperation.ADD,
        )

    assert captured.value.code is RegionCorrectionIssueCode.STALE_SESSION
