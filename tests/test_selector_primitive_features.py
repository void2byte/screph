import json
from types import SimpleNamespace

import networkx as nx
import pytest
from PySide6.QtCore import QPointF, Qt, QTranslator
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.save_profile_service import (
    get_default_save_profile,
    normalize_save_profile,
    save_profile_to_dict,
)
from screen_selector.selector.application.feature_issue_service import (
    FeatureIssue,
    FeatureIssueSeverity,
    validate_feature,
)
from screen_selector.selector.application.feature_status import (
    FEATURE_STATUS_ERROR,
    FEATURE_STATUS_OK,
    FEATURE_STATUS_WARNING,
    feature_statuses_for_features,
)
from screen_selector.selector.application.feature_operation_history import (
    compact_feature_operation_history,
)
from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (CanvasPixelSourceResolver)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.application.feature_semantic_overlay import (
    feature_semantic_overlays_for_features,
)
from screen_selector.selector.domain.feature_sampling import summarize_static_diff
from screen_selector.selector.ui.canvas.features.controller import (
    FeatureController as _FeatureController,
)
from screen_selector.selector.ui.canvas.rendering.projection_builder import (_feature_owner_highlight_id)
from screen_selector.selector.ui.canvas.elements.controller import (ElementController)
from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (MagneticLassoOptions)
from screen_selector.selector.ui.canvas.rendering.feature_renderer_view import (FeatureRendererView)
from screen_selector.selector.application.creation_tools import (
    CreationIntent,
    CreationSpec,
)
from screen_selector.selector.application.region_draft import (
    RegionDraft,
    RegionDraftContext,
    RegionDraftOwnerToken,
)
from screen_selector.shared.enums import InteractionMode, ResizeHandleType
from screen_selector.selector.domain.features import (
    FeatureMatch,
    FeatureGeometry,
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.ui.canvas.coordinates import ImageCoordinateMapper
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.persistence.serializers import (
    feature_asset_envelope_for_slot,
    feature_match_from_dict,
    feature_match_to_dict,
    image_primitive_feature_from_dict,
    image_primitive_feature_to_dict,
    project_image_primitive_feature_dict,
)
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.artifact_refs import (
    build_feature_artifact_layout,
)
from screen_selector.selector.persistence.feature_artifact_writer import (
    build_feature_mask_image,
)
from screen_selector.selector.ui.info_panel.views.feature_properties_widget import (
    FeaturePropertiesWidget,
)
from screen_selector.selector.ui.info_panel.element_graph import build_element_graph
from screen_selector.selector.ui.info_panel.views.element_tree_widget import (
    ElementTreeWidget,
)
from screen_selector.selector.ui.feature_assets_review_widget import (
    FeatureAssetsReviewWidget,
)


_APP = QApplication.instance() or QApplication([])


class _SignalProbe:
    def __init__(self):
        self.values = []
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        self.values.append(args)
        for callback in tuple(self.callbacks):
            callback(*args)


class _FeatureAssetsPrefixTranslator(QTranslator):
    def translate(self, context, source_text, disambiguation=None, n=-1):
        del disambiguation, n
        if context in {"FeatureAssetsReviewWidget", "_ReviewPreviewLabel"}:
            return f"translated:{source_text}"
        return ""


class FeatureController(_FeatureController):
    def __init__(self, *args, main_window_logic=None, **kwargs):
        if main_window_logic is None:
            main_window_logic = SimpleNamespace(
                settings_manager=_ModeSettingsManager("general")
            )
        super().__init__(
            *args,
            main_window_logic=main_window_logic,
            **kwargs,
        )


class _FakeCanvas:
    def __init__(self):
        from screen_selector.selector.ui.authoring.frames.context import (FrameActionState)
        self.frame_action_state = FrameActionState()
        self._next_subject_numeric_id = 1
        self.selected_feature_id = None
        self.selected_feature_match_id = None
        self.hover_feature_id = None
        self.update_calls = 0
        self.features_changed_signal = _SignalProbe()
        self.voice_annotation_requested_on_canvas = _SignalProbe()
        self.data_manager = SimpleNamespace(trigger_auto_save=lambda: None)
        self.graph_manager = SimpleNamespace(
            select_element=lambda _element_id: None,
            selected_element_id=None,
            allocate_subject_numeric_id=self._allocate_subject_numeric_id,
            reserve_subject_numeric_id=self._reserve_subject_numeric_id,
        )
        self.elements_map = {}
        self.edges_map = {}
        self.feature_matches_map = {}
        self.main_window_logic = None
        self.element_controller = None
        self.selection_subject = None
        self.locked_objects = set()
        self.feature_operation_history = []
        self.image_context = SimpleNamespace(raw_size_px={})
        self.selection_area_service = SimpleNamespace(
            mark_membership_stale_for_feature=lambda _feature_id, reason="": (),
            mark_membership_stale_for_element=lambda _element_id, reason="": (),
            auto_parent_created_element=lambda _element_id, reason="": (),
            auto_collect_contained_elements=lambda _element_id, reason="": (),
        )

    @staticmethod
    def geometry_source_revision_token():
        return "test-source@presentation:1"

    @staticmethod
    def magnetic_lasso_options():
        return MagneticLassoOptions()

    def _allocate_subject_numeric_id(self, occupied_ids=None):
        occupied = {str(item) for item in (occupied_ids or set())}
        while str(self._next_subject_numeric_id) in occupied:
            self._next_subject_numeric_id += 1
        value = str(self._next_subject_numeric_id)
        self._next_subject_numeric_id += 1
        return value

    def _reserve_subject_numeric_id(self, numeric_id):
        value = int(str(numeric_id))
        self._next_subject_numeric_id = max(
            self._next_subject_numeric_id,
            value + 1,
        )
        return value > 0

    def update_view(self):
        self.update_calls += 1

    def mark_canonical_markup_dirty(self):
        marker = getattr(self.main_window_logic, "mark_dirty", None)
        if callable(marker):
            marker()

    def set_selection_subject(self, subject):
        self.selection_subject = subject

    def is_feature_visible(self, _feature_id):
        return True

    def is_object_locked(self, kind, object_id):
        return (str(kind), str(object_id)) in self.locked_objects

    def require_objects_unlocked(self, object_refs, *, operation):
        del operation
        return not any(
            self.is_object_locked(kind, object_id)
            for kind, object_id in object_refs
        )

    def project_canvas_object_state(self):
        return {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        }

    def restore_project_canvas_object_state(self, _payload):
        return None

    def project_canvas_layer_state(self):
        return {
            "layers": [
                {"id": layer_id, "visible": True, "opacity": 1.0}
                for layer_id in (
                    "base", "cv", "annotations", "features", "agent", "measurements"
                )
            ]
        }

    def restore_project_canvas_layer_state(self, _payload):
        return None

    def record_feature_operation_result(self, result):
        self.feature_operation_history.append(result.as_dict())
        self.feature_operation_history = self.feature_operation_history[-100:]

    def feature_operation_history_for_project(self):
        return [dict(entry) for entry in self.feature_operation_history]

    def set_feature_operation_history_for_project(self, entries):
        self.feature_operation_history = [
            dict(entry)
            for entry in entries
            if isinstance(entry, dict)
        ][-100:]


class _FeatureVisibilityCanvas(_FakeCanvas):
    def __init__(self, hidden_feature_ids=()):
        super().__init__()
        self.hidden_feature_ids = {
            str(feature_id) for feature_id in hidden_feature_ids
        }

    def is_feature_visible(self, feature_id):
        return str(feature_id) not in self.hidden_feature_ids


class _FakeView:
    scale_factor = 1.0

    def __init__(self, base_pixmap=None):
        self.base_pixmap = base_pixmap

    def map_widget_to_canvas(self, point):
        return QPointF(point)

    def screen(self):
        return None


class _FakeSettingsManager:
    def get_setting(self, _key, default=None, **_kwargs):
        return default


def _install_pixel_resolver(canvas, image: QImage) -> None:
    source = CanvasImageSource.from_qimage(image, source_ref="test-magnetic-lasso")
    canvas.canvas_pixel_source_resolver = CanvasPixelSourceResolver(
        source_provider=lambda: source,
        revision_provider=lambda: (1, 1),
    )


class _ModeSettingsManager:
    def __init__(self, app_mode: str):
        self.app_mode = str(app_mode)

    def get_setting(self, key, default=None, expected_type=None):
        value = self.app_mode if key == "selector.app_mode" else default
        return expected_type(value) if expected_type is not None else value


class _FakeElementGraph:
    def __init__(self):
        self.elements = {}
        self.selected_element_id = None

    def add_element(self, element):
        element.id = str(len(self.elements) + 1)
        self.elements[element.id] = element
        return element.id

    def select_element(self, element_id):
        self.selected_element_id = element_id


class _FakeElementCanvas(_FakeCanvas):
    def __init__(self):
        super().__init__()
        self.graph_manager = _FakeElementGraph()
        self.data_manager = SimpleNamespace(trigger_auto_save=lambda: None)

    def begin_geometry_edit(self, _element_id):
        return True




from screen_selector.selector.domain.graph import GraphManager
from tests.selector_project_load_support import ProjectLoadTestHost


class _RoundtripCanvas(ProjectLoadTestHost, _FakeCanvas):
    def __init__(self, base_image):
        super().__init__()
        self.features_map = {}
        self.graph_manager = GraphManager()
        self.canvas_view = _FakeView(base_image)
        self.current_project_file_path = ""
        self.initialize_project_load_host()

    def clear_all_data(self):
        self.elements_map = {}
        self.features_map = {}
        self.feature_matches_map = {}
        self.graph_manager.clear_all_data()

    def set_base_image(self, _pixmap):
        return None


def test_canvas_image_context_mapper_centralizes_coordinate_transforms():
    context = CanvasImageContext.from_capture_context(
        {
            "source_screenshot_id": "shot_abc",
            "source_image_ref": "project_artifacts/context/base.png",
            "source_image_hash": "abc123",
            "raw_size_px": {"w": 200, "h": 100},
            "device_pixel_ratio": 2.0,
            "capture_origin": {"x": 100, "y": 200},
            "logical_window_rect": {"x": 50, "y": 100, "w": 80, "h": 60},
            "window_client_logical_rect": {"x": 55, "y": 105, "w": 70, "h": 50},
        }
    )
    mapper = ImageCoordinateMapper(context, scale_factor=2.0)

    canvas_point = mapper.widget_to_canvas(QPointF(40, 60))
    assert (canvas_point.x(), canvas_point.y()) == (20, 30)
    widget_point = mapper.canvas_to_widget(QPointF(20, 30))
    assert (widget_point.x(), widget_point.y()) == (40, 60)
    assert context.coordinate_contract() == {
        "space": "screenshot_raw_px",
        "units": "px",
        "origin": "top_left",
        "source_screenshot_id": "shot_abc",
        "source_image_ref": "project_artifacts/context/base.png",
        "source_image_sha256": "abc123",
        "raw_size_px": {"w": 200, "h": 100},
    }
    assert mapper.transform_xy(
        20,
        30,
        source_space="screenshot_raw_px",
        target_space="screen_physical_px",
    ) == (120, 230)
    assert mapper.transform_xy(
        20,
        30,
        source_space="screenshot_raw_px",
        target_space="window_logical_px",
    ) == (10, 15)
    assert mapper.transform_xy(
        10,
        15,
        source_space="window_logical_px",
        target_space="screenshot_raw_px",
    ) == (20, 30)


def _region_draft_context(shape: str) -> RegionDraftContext:
    return RegionDraftContext.create(
        spec=CreationSpec(CreationIntent.FEATURE_REGION, shape),
        owner=RegionDraftOwnerToken(
            pane_id="primary",
            interaction_lease_id=1,
            mode_revision=1,
            source_revision=1,
            context_revision=1,
            material_revision=1,
            tool_options_revision=1,
            coordinate_space_token="test-coordinate-space",
        ),
        source_revision_token="test-source@1",
    )


def test_region_draft_preview_and_close_state_are_shared_between_tools():
    start = QPointF(10, 20)
    near_start = QPointF(13, 24)
    far_from_start = QPointF(40, 50)

    polygon = RegionDraft.polygon(
        _region_draft_context("polygon"),
        points=[start, QPointF(30, 20)],
    ).update_polygon_preview(near_start, 6)
    assert not polygon.close_requested
    assert polygon.preview_payload()["preview"] == (13.0, 24.0)
    polygon = polygon.add_point(QPointF(30, 40)).update_polygon_preview(near_start, 6)
    polygon_payload = polygon.preview_payload()
    assert polygon.close_requested is True
    assert polygon_payload["preview"] == (10.0, 20.0)
    assert polygon_payload["points"] == ((10.0, 20.0), (30.0, 20.0), (30.0, 40.0))

    polygon = polygon.update_polygon_preview(far_from_start, 6)
    assert polygon.close_requested is False
    assert polygon.preview_payload()["preview"] == (40.0, 50.0)

    path = RegionDraft.path(
        _region_draft_context("path"),
        points=[start, QPointF(30, 20)],
    ).append_path_point(near_start, 6)
    payload = path.preview_payload()
    assert path.is_close_requested(min_points=3)
    assert payload["closure_hint"] is True
    assert payload["hint_point"] == (10.0, 20.0)


class _FakeMouseEvent:
    def __init__(self, point):
        self._point = QPointF(point)

    def button(self):
        return Qt.MouseButton.LeftButton

    def buttons(self):
        return Qt.MouseButton.LeftButton

    def position(self):
        return QPointF(self._point)


def _make_element_controller_with_element(element: ScreenElement):
    elements = {element.id: element}
    canvas = _FakeElementCanvas()
    graph = canvas.graph_manager
    graph.elements = elements
    controller = ElementController(
        view=_FakeView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    canvas.element_controller = controller
    return controller, graph


def test_element_resize_hit_test_accepts_edges_and_zoom_stable_targets():
    controller, _graph = _make_element_controller_with_element(
        ScreenElement(100, 100, 200, 180, id="1", uuid_val="u1")
    )
    element = controller.elements_cache["1"]

    assert (
        controller._get_resize_handle_at_point(element, QPointF(150, 94))
        == ResizeHandleType.TOP_MIDDLE
    )
    assert (
        controller._get_resize_handle_at_point(element, QPointF(94, 140))
        == ResizeHandleType.MIDDLE_LEFT
    )
    assert (
        controller._get_resize_handle_at_point(element, QPointF(93, 93))
        == ResizeHandleType.TOP_LEFT
    )

    controller.view.scale_factor = 0.5
    assert (
        controller._get_resize_handle_at_point(element, QPointF(150, 84))
        == ResizeHandleType.TOP_MIDDLE
    )
    assert (
        controller.get_resize_handles_rects("1")[ResizeHandleType.TOP_MIDDLE].height()
        >= 18
    )




def test_primitive_feature_serializer_roundtrip_pattern():
    feature = ImagePrimitiveFeature(
        id="feat_test",
        kind=FeatureKind.PATTERN,
        name="Login button",
        description_human="Click the login button when the form is ready.",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 10, "y": 20, "w": 30, "h": 40},
        ),
        pattern={"similarity": 0.85, "exact": False, "resize_factor": 1.0},
        target_point=FeaturePoint(25, 40),
        target_offset={"dx": 15, "dy": 20},
        summary={"area_px": 1200},
        source={
            "source_image_id": "shot_001",
            "source_image_ref": "context/source_images/shot_001/full_image.png",
            "source_image_sha256": "source-hash",
        },
        authoring_selector_mode="gui_automation",
    )

    payload = image_primitive_feature_to_dict(feature)
    restored = image_primitive_feature_from_dict(payload)

    assert payload["kind"] == "pattern"
    assert payload["geometry"]["bbox"] == {"x": 10, "y": 20, "w": 30, "h": 40}
    assert payload["geometry"]["space"] == "screenshot_raw_px"
    assert payload["geometry"]["units"] == "px"
    assert payload["geometry"]["origin"] == "top_left"
    assert payload["pattern"]["matcher"] == "opencv_template"
    assert payload["pattern"]["min_score"] == 0.85
    assert payload["target_point"]["units"] == "px"
    assert payload["target_point"]["origin"] == "top_left"
    assert restored.kind == FeatureKind.PATTERN
    assert restored.target_point is not None
    assert restored.target_point.as_tuple() == (25, 40)
    assert restored.pattern["similarity"] == 0.85
    assert restored.description_human == "Click the login button when the form is ready."
    assert restored.source == {
        "source_image_id": "shot_001",
        "source_image_ref": "context/source_images/shot_001/full_image.png",
        "source_image_sha256": "source-hash",
    }
    assert payload["authoring_selector_mode"] == "gui_automation"
    assert restored.authoring_selector_mode == "gui_automation"


def test_primitive_feature_restores_assets_envelope_as_internal_asset_meta():
    payload = {
        "id": "feat_asset_envelope",
        "kind": "pattern",
        "assets": [
            {
                "kind": "crop",
                "role": "source_crop",
                "artifact_ref": "features/feat_asset/source_crop.png",
                "sha256": "abc123",
                "size_px": {"w": 30, "h": 40},
                "source": {
                    "created_from_screenshot_sha256": "shot_hash",
                    "bbox_at_capture": {"x": 10, "y": 20, "w": 30, "h": 40},
                },
                "lifecycle": {
                    "stale": False,
                    "generated_at": "2026-04-26T00:00:00Z",
                },
            }
        ],
    }
    restored = image_primitive_feature_from_dict(
        payload
    )

    assert restored.asset_ref == "features/feat_asset/source_crop.png"
    assert restored.asset_meta["crop"]["sha256"] == "abc123"
    assert restored.asset_meta["crop"]["created_from_source_image_hash"] == "shot_hash"
    envelope = feature_asset_envelope_for_slot(restored, "crop")
    assert envelope["ref"] == "features/feat_asset/source_crop.png"
    assert envelope["sha256"] == "abc123"
    assert envelope["created_from_screenshot_sha256"] == "shot_hash"
    assert feature_asset_envelope_for_slot(payload, "source_crop")["ref"] == (
        "features/feat_asset/source_crop.png"
    )
    assert feature_asset_envelope_for_slot(
        {"assets": [{"kind": "mask", "ref": "features/feat_asset/mask.png"}]},
        "mask",
    )["ref"] == "features/feat_asset/mask.png"


def test_image_primitive_feature_marks_saved_assets_stale():
    feature = ImagePrimitiveFeature(
        id="feat_assets",
        kind=FeatureKind.PATTERN,
        asset_meta={
            "crop": {"ref": "features/feat_assets/source_crop.png", "stale": False},
            "preview": {"ref": "features/feat_assets/preview.png"},
        },
    )

    assert feature.mark_assets_stale("target_changed")
    assert feature.asset_meta["crop"]["stale"] is True
    assert feature.asset_meta["crop"]["stale_reason"] == "target_changed"
    assert feature.asset_meta["preview"]["stale"] is True
    assert feature.asset_meta["preview"]["stale_reason"] == "target_changed"
    assert not feature.mark_assets_stale("target_changed")


def test_point_geometry_features_keep_shape_in_roundtrip_and_llm_projection():
    feature = ImagePrimitiveFeature(
        id="feat_path",
        kind=FeatureKind.REGION,
        name="Free contour",
        description_human="Use this non-rectangular area as a visual anchor.",
        geometry=FeatureGeometry(
            type="polygon",
            bbox={"x": 10, "y": 20, "w": 30, "h": 25},
            points=[(10.0, 20.0), (40.0, 20.0), (35.0, 45.0)],
        ),
    )

    payload = image_primitive_feature_to_dict(feature)
    restored = image_primitive_feature_from_dict(payload)
    llm = project_image_primitive_feature_dict(payload, {"mode": "llm"})

    assert payload["geometry"]["type"] == "polygon"
    assert payload["geometry"]["points"] == [
        [10.0, 20.0],
        [40.0, 20.0],
        [35.0, 45.0],
    ]
    assert restored.geometry is not None
    assert restored.geometry.points == [
        (10.0, 20.0),
        (40.0, 20.0),
        (35.0, 45.0),
    ]
    assert llm["geometry"]["type"] == "polygon"
    assert llm["geometry"]["points"] == payload["geometry"]["points"]


def test_feature_match_serializer_roundtrip():
    match = FeatureMatch(
        id="match_1",
        feature_id="feat_1",
        kind="pattern_match",
        bbox={"x": 10, "y": 20, "w": 30, "h": 40},
        score=0.93,
        target_point=FeaturePoint(25, 40),
        source="manual_selection",
        coordinate_contract={
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
            "source_image_ref": "context/source.png",
            "source_image_sha256": "shot_hash",
            "raw_size_px": {"w": 100, "h": 80},
        },
        source_image={
            "source_image_id": "shot_001",
            "source_image_ref": "context/source.png",
            "source_image_sha256": "shot_hash",
        },
        description_human="Expected button location after opening the form.",
        properties={"note": "seed"},
    )

    payload = feature_match_to_dict(match)
    restored = feature_match_from_dict(payload)

    assert payload["feature_id"] == "feat_1"
    assert payload["kind"] == "pattern_match"
    assert payload["bbox"] == {"x": 10, "y": 20, "w": 30, "h": 40}
    assert payload["coordinate_contract"] == {
        "space": "screenshot_raw_px",
        "units": "px",
        "origin": "top_left",
        "source_image_ref": "context/source.png",
        "source_image_sha256": "shot_hash",
        "raw_size_px": {"w": 100, "h": 80},
    }
    assert payload["source_image"] == {
        "source_image_id": "shot_001",
        "source_image_ref": "context/source.png",
        "source_image_sha256": "shot_hash",
    }
    assert payload["target_point"] == {
        "x": 25,
        "y": 40,
        "space": "screenshot_raw_px",
        "units": "px",
        "origin": "top_left",
    }
    assert restored.id == "match_1"
    assert restored.feature_id == "feat_1"
    assert restored.score == 0.93
    assert restored.coordinate_contract["source_image_sha256"] == "shot_hash"
    assert restored.source_image["source_image_ref"] == "context/source.png"
    assert restored.target_point is not None
    assert restored.target_point.as_tuple() == (25, 40)


def test_static_diff_sampling_compares_two_feature_regions():
    image = QImage(2, 2, QImage.Format.Format_RGB32)
    image.setPixelColor(0, 0, QColor(0, 0, 0))
    image.setPixelColor(1, 0, QColor(0, 0, 0))
    image.setPixelColor(0, 1, QColor(0, 0, 0))
    image.setPixelColor(1, 1, QColor(255, 255, 255))

    diff = summarize_static_diff(
        image,
        FeatureGeometry(type="rect", bbox={"x": 0, "y": 0, "w": 2, "h": 1}),
        FeatureGeometry(type="rect", bbox={"x": 0, "y": 1, "w": 2, "h": 1}),
        threshold=16,
    )

    assert diff["threshold"] == 16
    assert diff["changed_pixels"] == 1
    assert diff["compared_pixels"] == 2
    assert diff["diff_percent"] == 50.0


def test_feature_controller_creates_static_diff_feature_with_voice_request():
    image = QImage(2, 2, QImage.Format.Format_RGB32)
    image.fill(QColor(0, 0, 0))
    image.setPixelColor(1, 1, QColor(255, 255, 255))
    features = {
        "feat_base": ImagePrimitiveFeature(
            id="feat_base",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 2, "h": 1},
            ),
        ),
        "feat_compare": ImagePrimitiveFeature(
            id="feat_compare",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 1, "w": 2, "h": 1},
            ),
        ),
    }
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(image),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    feature_id = controller.create_static_diff_feature(
        "feat_base",
        "feat_compare",
        threshold=16,
    )

    assert feature_id is not None
    feature = features[feature_id]
    assert feature.kind == FeatureKind.STATIC_DIFF
    assert feature.base_feature_id == "feat_base"
    assert feature.compare_feature_id == "feat_compare"
    assert feature.diff["diff_percent"] == 50.0
    assert feature.geometry is not None
    assert feature.geometry.type == "rect"
    assert canvas.voice_annotation_requested_on_canvas.values == [(feature_id,)]


def test_feature_controller_records_active_authoring_mode_on_creation():
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache={},
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("gui_automation"),
        ),
    )
    feature = ImagePrimitiveFeature(
        id="feature-mode",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
    )

    assert controller.store._add_feature(feature) is True
    assert feature.authoring_selector_mode == "gui_automation"


def test_pixel_creation_marks_membership_stale_without_hidden_owner_assignment():
    area = ScreenElement(id="1", name="Area", x1=0, y1=0, x2=20, y2=20)
    feature = ImagePrimitiveFeature(
        id="feature-pixel",
        kind=FeatureKind.PIXEL,
        name="Pixel",
    )
    features = {}
    canvas = _FakeCanvas()
    stale_calls = []
    canvas.selection_area_service = SimpleNamespace(
        mark_membership_stale_for_feature=lambda feature_id, reason="": stale_calls.append(
            (feature_id, reason)
        )
    )
    tree = ElementTreeWidget()
    projected_graphs = []

    def refresh_combined_subject_views():
        tree.update_tree(
            {area.id: area},
            None,
            features_data=features,
        )
        projected_graphs.append(
            build_element_graph(
                {area.id: area},
                features_data=features,
            )
        )

    canvas.features_changed_signal.connect(refresh_combined_subject_views)
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
    )
    controller.feature_selected.connect(
        lambda feature_id: tree.select_item_in_tree(
            feature_id,
            emit_signal=False,
        )
    )

    try:
        assert controller.store._add_feature(feature) is True

        feature_item = tree.element_item_map[feature.id]
        assert feature.owner_element_id == ""
        assert feature_item.parent() is None
        assert tree.currentItem() is feature_item
        assert stale_calls == [(feature.id, "feature_created")]

        graph = projected_graphs[-1]
        assert {node.node_id for node in graph.nodes} == {area.id, feature.id}
        assert not any(
            edge.source == area.id
            and edge.target == feature.id
            and edge.kind == "owns_feature"
            for edge in graph.edges
        )
    finally:
        tree.close()
        tree.deleteLater()


def test_feature_creation_rolls_back_when_membership_stale_mark_fails():
    canvas = _FakeCanvas()

    def _raise_stale_mark(_feature_id, reason=""):
        raise RuntimeError("stale mark failed")

    canvas.selection_area_service = SimpleNamespace(
        mark_membership_stale_for_feature=_raise_stale_mark
    )
    created = []
    selected = []
    controller = FeatureController(
        view=_FakeView(),
        features_cache={},
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("general"),
            update_status_bar=lambda message: selected.append(message),
        ),
    )
    controller.feature_created.connect(created.append)
    controller.feature_selected.connect(lambda feature_id: selected.append(feature_id))
    feature = ImagePrimitiveFeature(
        id="feature-pixel",
        kind=FeatureKind.PIXEL,
        point=FeaturePoint(10, 10),
    )

    assert controller.store._add_feature(feature) is False
    assert controller.features_cache == {}
    assert canvas.features_changed_signal.values == []
    assert canvas.voice_annotation_requested_on_canvas.values == []
    assert created == []
    assert canvas.selected_feature_id is None
    assert selected == [
        "Признак не создан: не удалось обновить состояние состава области."
    ]


def test_feature_controller_blocks_direct_creation_in_industrial_mode():
    canvas = _FakeCanvas()
    status_messages = []
    controller = FeatureController(
        view=_FakeView(),
        features_cache={},
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("industrial"),
            update_status_bar=status_messages.append,
        ),
    )
    feature = ImagePrimitiveFeature(
        id="feature-industrial",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
    )

    assert controller.store._add_feature(feature) is False
    assert not controller.features_cache
    assert status_messages == [
        "Операция с признаком 'add_feature' недоступна в режиме 'industrial'."
    ]


def test_feature_controller_blocks_match_update_in_industrial_mode():
    feature = ImagePrimitiveFeature(
        id="feature-industrial",
        kind=FeatureKind.REGION,
    )
    match = FeatureMatch(
        id="match-industrial",
        feature_id=feature.id,
        kind="manual_match",
        score=0.25,
    )
    canvas = _FakeCanvas()
    canvas.feature_matches_map[match.id] = match
    status_messages = []
    controller = FeatureController(
        view=_FakeView(),
        features_cache={feature.id: feature},
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("industrial"),
            update_status_bar=status_messages.append,
        ),
    )

    assert controller.update_match(match.id, score=0.9) is False
    assert match.score == 0.25
    assert status_messages


def test_feature_controller_updates_confirmed_industrial_region_programmatically():
    current = ImagePrimitiveFeature(
        id="feature-industrial-update",
        kind=FeatureKind.REGION,
        name="Before",
    )
    proposed = ImagePrimitiveFeature(
        id=current.id,
        kind=FeatureKind.REGION,
        name="After",
        created_at=current.created_at,
        updated_at=current.updated_at,
    )
    canvas = _FakeCanvas()
    features = {current.id: current}
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("industrial"),
            update_status_bar=lambda _message: None,
        ),
    )

    assert controller.update_feature_programmatically(proposed, select=False) is True
    assert features[current.id] is proposed
    assert proposed.name == "After"
    assert proposed.updated_at != current.updated_at
    assert canvas.features_changed_signal.values


def test_feature_controller_rejects_industrial_programmatic_kind_change():
    current = ImagePrimitiveFeature(
        id="feature-industrial-kind",
        kind=FeatureKind.REGION,
    )
    proposed = ImagePrimitiveFeature(
        id=current.id,
        kind=FeatureKind.PATTERN,
    )
    canvas = _FakeCanvas()
    features = {current.id: current}
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("industrial"),
            update_status_bar=lambda _message: None,
        ),
    )

    assert controller.update_feature_programmatically(proposed) is False
    assert features[current.id] is current


def test_element_controller_separates_programmatic_create_and_update():
    elements: dict[str, ScreenElement] = {}
    autosaves: list[str] = []
    canvas = SimpleNamespace(
        elements_changed_signal=_SignalProbe(),
        data_manager=SimpleNamespace(
            trigger_auto_save=lambda: autosaves.append("save")
        ),
        require_objects_unlocked=lambda _refs, operation: bool(operation),
    )
    graph = SimpleNamespace(elements=elements, graph=nx.DiGraph())
    controller = ElementController(
        view=_FakeView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    created = ScreenElement(0, 0, 10, 10, id="element-programmatic")
    replacement = ScreenElement(2, 3, 12, 13, id=created.id, name="Updated")

    assert controller.add_element_programmatically(created) is True
    assert controller.add_element_programmatically(replacement) is False
    assert elements[created.id] is created
    graph.graph.add_node(created.id, data=created)
    assert controller.update_element_programmatically(replacement) is True
    assert elements[created.id] is replacement
    assert graph.graph.nodes[created.id]["data"] is replacement
    assert autosaves == ["save", "save"]


def test_feature_controller_does_not_start_creation_session_in_uav_mode():
    canvas = _FakeCanvas()
    status_messages = []
    controller = FeatureController(
        view=_FakeView(),
        features_cache={},
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("uav"),
            update_status_bar=status_messages.append,
        ),
    )

    handled = controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(5, 6)),
        InteractionMode.CREATE_FEATURE_REGION,
    )

    assert handled is True
    assert controller.is_creating_feature is False
    assert controller.region_draft is None
    assert status_messages


def test_feature_controller_updates_fields_through_guarded_command():
    feature = ImagePrimitiveFeature(
        id="feature-update",
        kind=FeatureKind.PATTERN,
        name="Before",
        pattern={"similarity": 0.8},
        asset_meta={"crop": {"stale": False}},
    )
    canvas = _FakeCanvas()
    dirty_calls = []
    controller = FeatureController(
        view=_FakeView(),
        features_cache={feature.id: feature},
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("general"),
            mark_dirty=lambda: dirty_calls.append(True),
        ),
    )
    canvas.main_window_logic = controller.main_window_logic

    assert controller.update_feature_fields(
        feature.id,
        name="After",
        pattern={"similarity": 0.95, "exact": True},
        stale_reason="pattern_changed",
    )
    assert feature.name == "After"
    assert feature.pattern == {"similarity": 0.95, "exact": True}
    assert feature.asset_meta["crop"]["stale"] is True
    assert canvas.features_changed_signal.values == [()]
    assert dirty_calls == [True]


def test_feature_controller_rejects_field_update_for_locked_feature():
    feature = ImagePrimitiveFeature(
        id="feature-locked-update",
        kind=FeatureKind.REGION,
        name="Before",
    )
    canvas = _FakeCanvas()
    canvas.locked_objects.add(("feature", feature.id))
    controller = FeatureController(
        view=_FakeView(),
        features_cache={feature.id: feature},
        canvas_controller=canvas,
        main_window_logic=SimpleNamespace(
            settings_manager=_ModeSettingsManager("general"),
        ),
    )

    assert controller.update_feature_fields(feature.id, name="After") is False
    assert feature.name == "Before"
    assert canvas.features_changed_signal.values == []


def test_feature_status_projection_distinguishes_ok_warning_and_error():
    features = {
        "ok": ImagePrimitiveFeature(
            id="ok",
            display_id="1",
            kind=FeatureKind.REGION,
            description_human="Stable region.",
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 10, "h": 10},
            ),
        ),
        "warning": ImagePrimitiveFeature(
            id="warning",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 20, "y": 0, "w": 10, "h": 10},
            ),
        ),
        "error": ImagePrimitiveFeature(
            id="error",
            display_id="3",
            kind=FeatureKind.PIXEL,
            description_human="Broken pixel.",
        ),
    }

    statuses = feature_statuses_for_features(features)

    assert statuses["ok"].status == FEATURE_STATUS_OK
    assert statuses["ok"].issue_count == 0
    assert statuses["ok"].status_filter_key == "feature:ok"
    assert statuses["warning"].status == FEATURE_STATUS_WARNING
    assert statuses["warning"].warning_count == 1
    assert statuses["warning"].error_count == 0
    assert statuses["warning"].status_filter_key == "feature:warning"
    assert statuses["error"].status == FEATURE_STATUS_ERROR
    assert statuses["error"].error_count == 1
    assert statuses["error"].top_issue_code == "feature_pixel_point_missing"
    assert statuses["error"].status_filter_key == "feature:error"


def test_feature_semantic_overlay_projects_owner_relations_and_mode():
    owner = ScreenElement(
        0,
        0,
        20,
        20,
        id="owner",
        display_id="7",
        name="Owner",
    )
    feature = ImagePrimitiveFeature(
        id="feature",
        display_id="8",
        kind=FeatureKind.REGION,
        owner_element_id=owner.id,
        authoring_selector_mode="gui_automation",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 2, "y": 2, "w": 5, "h": 5},
        ),
    )
    related = Edge(
        EdgeEndpoint.feature(feature.id),
        EdgeEndpoint.element(owner.id),
        id="related",
    )
    same_id_element_edge = Edge(
        EdgeEndpoint.element(feature.id),
        EdgeEndpoint.element(owner.id),
        id="same-id-element",
    )

    semantic = feature_semantic_overlays_for_features(
        {feature.id: feature},
        elements_map={owner.id: owner},
        edges_map={
            related.id: related,
            same_id_element_edge.id: same_id_element_edge,
        },
        active_selector_mode="gui_automation",
    )[feature.id]

    assert semantic.kind_badge == "REG"
    assert semantic.display_id == "8"
    assert semantic.owner_element_id == owner.id
    assert semantic.owner_label == "7"
    assert semantic.relation_count == 1
    assert semantic.mode_badge == "GUI"
    assert semantic.mode_scope == "active"


def test_feature_semantic_overlay_marks_foreign_and_unscoped_modes():
    foreign = ImagePrimitiveFeature(
        id="foreign",
        kind=FeatureKind.REGION,
        authoring_selector_mode="gui_automation",
    )
    unscoped = ImagePrimitiveFeature(
        id="unscoped",
        kind=FeatureKind.REGION,
    )

    semantics = feature_semantic_overlays_for_features(
        {foreign.id: foreign, unscoped.id: unscoped},
        active_selector_mode="general",
    )

    assert semantics[foreign.id].mode_scope == "foreign"
    assert semantics[foreign.id].mode_badge == "GUI!"
    assert semantics[unscoped.id].mode_scope == "unscoped"
    assert semantics[unscoped.id].mode_badge == "?"


def test_feature_owner_highlight_prefers_selected_then_hovered_feature():
    selected = ImagePrimitiveFeature(
        id="selected",
        kind=FeatureKind.REGION,
        owner_element_id="selected-owner",
    )
    hovered = ImagePrimitiveFeature(
        id="hovered",
        kind=FeatureKind.REGION,
        owner_element_id="hover-owner",
    )
    controller = SimpleNamespace(
        selected_feature_id=selected.id,
        hover_feature_id=hovered.id,
    )
    elements = {
        "selected-owner": object(),
        "hover-owner": object(),
    }

    assert _feature_owner_highlight_id(
        controller,
        elements,
        {selected.id: selected, hovered.id: hovered},
    ) == "selected-owner"
    assert _feature_owner_highlight_id(
        controller,
        elements,
        {hovered.id: hovered},
    ) == "hover-owner"














def test_feature_renderer_draws_error_status_badge():
    image = QImage(80, 60, QImage.Format.Format_ARGB32)
    image.fill(QColor(255, 255, 255))
    feature = ImagePrimitiveFeature(
        id="error-region",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 20, "y": 30, "w": 20, "h": 15},
        ),
    )
    painter = QPainter(image)
    try:
        FeatureRendererView().draw_features(
            painter,
            {feature.id: feature},
            feature_statuses={
                feature.id: {"feature_issue_status": "error"},
            },
        )
    finally:
        painter.end()

    badge_pixels = [
        image.pixelColor(x, y)
        for y in range(10, 28)
        for x in range(42, 60)
    ]
    assert any(
        color.red() > 150
        and color.red() > color.green() + 50
        and color.red() > color.blue() + 50
        for color in badge_pixels
    )


def test_feature_renderer_draws_semantic_badges_for_selected_feature():
    image = QImage(150, 70, QImage.Format.Format_ARGB32)
    image.fill(QColor(255, 255, 255))
    feature = ImagePrimitiveFeature(
        id="semantic-region",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 20, "y": 35, "w": 30, "h": 20},
        ),
    )
    painter = QPainter(image)
    try:
        FeatureRendererView().draw_features(
            painter,
            {feature.id: feature},
            selected_feature_id=feature.id,
            feature_semantics={
                feature.id: {
                    "feature_kind_badge": "REG",
                    "display_id": "8",
                    "feature_owner_label": "7",
                    "feature_relation_count": 2,
                    "feature_mode_badge": "GUI",
                },
            },
        )
    finally:
        painter.end()

    badge_pixels = [
        image.pixelColor(x, y)
        for y in range(15, 34)
        for x in range(20, 140)
    ]
    assert any(
        color.blue() > 120 and color.red() < 100
        for color in badge_pixels
    )


def test_feature_controller_derived_feature_actions_request_voice():
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.REGION,
            name="Anchor",
            description_human="Existing anchor.",
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            ),
            asset_ref="features/feat_region/source_crop.png",
            asset_meta={
                "crop": {
                    "ref": "features/feat_region/source_crop.png",
                    "sha256": "abc123",
                },
            },
        )
    }
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(image),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    duplicate_id = controller.duplicate_feature("feat_region")
    pattern_id = controller.convert_feature_to_pattern("feat_region")
    grid_id = controller.create_grid_from_feature("feat_region")

    assert duplicate_id is not None
    assert pattern_id is not None
    assert grid_id is not None
    assert features[duplicate_id].id != "feat_region"
    assert features[duplicate_id].asset_ref == ""
    assert features[duplicate_id].asset_meta == {}
    assert features[pattern_id].kind == FeatureKind.PATTERN
    assert features[pattern_id].target_point is not None
    assert features[grid_id].kind == FeatureKind.REGION_GRID
    assert features[grid_id].grid["rows"] == 3
    assert canvas.voice_annotation_requested_on_canvas.values == [
        (duplicate_id,),
        (pattern_id,),
        (grid_id,),
    ]


def test_feature_controller_creates_sikulix_style_derived_regions():
    image = QImage(80, 60, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.REGION,
            name="Anchor",
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 20, "y": 15, "w": 10, "h": 8},
            ),
        )
    }
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(image),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    grow_id = controller.create_derived_region_feature(
        "feat_region",
        operation="grow",
        amount=5,
    )
    left_id = controller.create_derived_region_feature(
        "feat_region",
        operation="left",
        amount=12,
    )
    inset_id = controller.create_derived_region_feature(
        "feat_region",
        operation="inset",
        amount=3,
    )

    assert grow_id is not None
    assert left_id is not None
    assert inset_id is not None
    assert features[grow_id].geometry is not None
    assert features[grow_id].geometry.bbox == {"x": 15, "y": 10, "w": 20, "h": 18}
    assert features[left_id].geometry is not None
    assert features[left_id].geometry.bbox == {"x": 8, "y": 15, "w": 12, "h": 8}
    assert features[inset_id].geometry is not None
    assert features[inset_id].geometry.bbox == {"x": 23, "y": 18, "w": 4, "h": 2}
    assert features[grow_id].properties["derived_from_feature_id"] == "feat_region"
    assert features[left_id].properties["derived_operation"] == "left"
    assert canvas.voice_annotation_requested_on_canvas.values == [
        (grow_id,),
        (left_id,),
        (inset_id,),
    ]


def test_feature_controller_attaches_feature_to_selected_element():
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            ),
        )
    }
    canvas = _FakeCanvas()
    canvas.set_selection_subject(SelectionSubject.element("1"))
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.attach_feature_to_selected_element("feat_region")
    assert features["feat_region"].owner_element_id == "1"


def test_feature_controller_detaches_feature_owner():
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.REGION,
            owner_element_id="1",
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            ),
        )
    }
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.detach_feature_owner("feat_region")
    assert features["feat_region"].owner_element_id == ""
    assert canvas.features_changed_signal.values
    assert canvas.update_calls == 1


def test_feature_controller_detach_owner_respects_feature_lock():
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.REGION,
            owner_element_id="1",
        )
    }
    canvas = _FakeCanvas()
    canvas.locked_objects.add(("feature", "feat_region"))
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert not controller.detach_feature_owner("feat_region")
    assert features["feat_region"].owner_element_id == "1"
    assert canvas.features_changed_signal.values == []


def test_feature_controller_target_edit_marks_saved_assets_stale():
    features = {
        "feat_pattern": ImagePrimitiveFeature(
            id="feat_pattern",
            kind=FeatureKind.PATTERN,
            description_human="Existing target anchor.",
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 40, "h": 20},
            ),
            target_point=FeaturePoint(20, 10),
            asset_meta={
                "crop": {"ref": "features/feat_pattern/source_crop.png", "stale": False},
                "preview": {"ref": "features/feat_pattern/preview.png", "stale": False},
            },
        )
    }
    canvas = _FakeCanvas()
    canvas.selected_feature_id = "feat_pattern"
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(7, 9)),
        InteractionMode.SET_FEATURE_TARGET,
    )
    feature = features["feat_pattern"]
    assert feature.target_point is not None
    assert feature.target_point.as_tuple() == (7, 9)
    assert feature.asset_meta["crop"]["stale"] is True
    assert feature.asset_meta["preview"]["stale_reason"] == "target_changed"








def test_feature_controller_creates_polygon_feature_with_voice_request():
    features = {}
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    for point in [QPointF(10, 10), QPointF(30, 10), QPointF(20, 30)]:
        assert controller.handle_mouse_press(
            _FakeMouseEvent(point),
            InteractionMode.CREATE_FEATURE_POLYGON,
        )
    assert controller.region_draft is not None
    assert controller.region_draft.shape == "polygon"
    assert controller.region_draft_payload()["points"] == (
        (10.0, 10.0),
        (30.0, 10.0),
        (20.0, 30.0),
    )
    controller.finish_polygon_creation()
    assert controller.region_draft is None

    feature = next(iter(features.values()))
    assert feature.kind == FeatureKind.REGION
    assert feature.geometry is not None
    assert feature.geometry.type == "polygon"
    assert feature.display_id == "1"
    assert feature.authoring_selector_mode == "general"
    assert feature.geometry.points == [(10.0, 10.0), (30.0, 10.0), (20.0, 30.0)]
    assert canvas.selected_feature_id == feature.id
    assert canvas.selection_subject.kind == SelectionSubjectKind.FEATURE
    assert canvas.selection_subject.id == feature.id
    assert canvas.voice_annotation_requested_on_canvas.values == [(feature.id,)]


def test_feature_controller_closes_polygon_from_region_draft_snap():
    features = {}
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    for point in [QPointF(10, 10), QPointF(30, 10), QPointF(20, 30)]:
        assert controller.handle_mouse_press(
            _FakeMouseEvent(point),
            InteractionMode.CREATE_FEATURE_POLYGON,
        )
    assert controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(11, 11)),
        InteractionMode.CREATE_FEATURE_POLYGON,
    )
    assert controller.region_draft is not None
    assert controller.region_draft.is_close_requested(min_points=2)
    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(11, 11)),
        InteractionMode.CREATE_FEATURE_POLYGON,
    )

    assert controller.region_draft is None
    feature = next(iter(features.values()))
    assert feature.geometry is not None
    assert feature.geometry.geometry_v1.closed is True


def test_feature_controller_creates_rect_feature_through_region_draft():
    features = {}
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(10, 10)),
        InteractionMode.CREATE_FEATURE_REGION,
    )
    assert controller.region_draft is not None
    assert controller.region_draft.shape == "rect"
    assert controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(30, 25)),
        InteractionMode.CREATE_FEATURE_REGION,
    )
    payload = controller.region_draft_payload()
    assert payload["type"] == "rect"
    assert payload["target"] == "feature"
    assert payload["bbox"] == {"x": 10, "y": 10, "w": 20, "h": 15}

    assert controller.handle_mouse_release(
        _FakeMouseEvent(QPointF(30, 25)),
        InteractionMode.CREATE_FEATURE_REGION,
    )
    assert controller.region_draft is None

    feature = next(iter(features.values()))
    assert feature.kind == FeatureKind.REGION
    assert feature.geometry is not None
    assert feature.geometry.bbox == {"x": 10, "y": 10, "w": 20, "h": 15}


def test_feature_controller_creates_ellipse_feature_through_region_draft():
    features = {}
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(10, 10)),
        InteractionMode.CREATE_FEATURE_ELLIPSE,
    )
    assert controller.region_draft is not None
    assert controller.region_draft.shape == "ellipse"
    assert controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(30, 25)),
        InteractionMode.CREATE_FEATURE_ELLIPSE,
    )
    payload = controller.region_draft_payload()
    assert payload["type"] == "ellipse"

    assert controller.handle_mouse_release(
        _FakeMouseEvent(QPointF(30, 25)),
        InteractionMode.CREATE_FEATURE_ELLIPSE,
    )

    feature = next(iter(features.values()))
    assert feature.kind == FeatureKind.REGION
    assert feature.geometry is not None
    assert feature.geometry.type == "ellipse"
    assert feature.geometry.bbox == {"x": 10, "y": 10, "w": 20, "h": 15}
    assert controller._geometry_contains_point(feature.geometry, QPointF(20, 17))
    assert not controller._geometry_contains_point(feature.geometry, QPointF(10, 10))


def test_feature_ellipse_artifact_mask_keeps_corners_outside_geometry():
    geometry = FeatureGeometry(
        type="ellipse",
        bbox={"x": 10, "y": 10, "w": 20, "h": 16},
    )

    mask = build_feature_mask_image(geometry, 20, 16)

    assert mask is not None
    assert mask.pixelColor(10, 8) == QColor(255, 255, 255, 255)
    assert mask.pixelColor(0, 0) == QColor(0, 0, 0, 255)


def test_feature_controller_rect_feature_save_load_roundtrip(tmp_path):
    image = QImage(48, 48, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    canvas = _RoundtripCanvas(image)
    controller = FeatureController(
        view=_FakeView(image),
        features_cache=canvas.features_map,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(10, 10)),
        InteractionMode.CREATE_FEATURE_REGION,
    )
    assert controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(30, 25)),
        InteractionMode.CREATE_FEATURE_REGION,
    )
    assert controller.handle_mouse_release(
        _FakeMouseEvent(QPointF(30, 25)),
        InteractionMode.CREATE_FEATURE_REGION,
    )
    feature = next(iter(canvas.features_map.values()))
    feature.description_human = "Region used as a visual anchor"
    canvas.feature_operation_history = [
        {
            "operation": "delete_feature_match",
            "subject_kind": "feature_match",
            "subject_id": "deleted_match",
            "ok": True,
            "status": "ok",
            "removed_relation_ids": [],
            "removed_match_ids": ["deleted_match"],
            "error": "",
            "recorded_at": "2026-07-02T12:00:00+00:00",
        }
    ]
    manager = DataManager(canvas)
    canvas.data_manager = manager
    project_path = tmp_path / "feature_roundtrip_project.json"

    assert manager.save_annotations(str(project_path), project_name="FeatureE2E")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_feature = saved_project["image_features"][0]
    assert saved_feature["display_id"] == "1"
    assert saved_feature["geometry"]["bbox"] == {"x": 10, "y": 10, "w": 20, "h": 15}
    assert saved_feature["description_human"] == "Region used as a visual anchor"
    assert saved_project["feature_operation_history"] == canvas.feature_operation_history

    load_canvas = _RoundtripCanvas(image)
    load_manager = DataManager(load_canvas)
    load_result = load_manager.load_annotations(str(project_path))
    loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded

    assert loaded is True
    loaded_feature = load_canvas.features_map[feature.id]
    assert loaded_feature.kind == FeatureKind.REGION
    assert loaded_feature.display_id == "1"
    assert loaded_feature.geometry is not None
    assert loaded_feature.geometry.bbox == {"x": 10, "y": 10, "w": 20, "h": 15}
    assert loaded_feature.description_human == "Region used as a visual anchor"
    assert load_canvas.feature_operation_history == canvas.feature_operation_history


def test_feature_controller_lasso_feature_save_writes_artifact_refs(tmp_path):
    image = QImage(48, 48, QImage.Format.Format_RGB32)
    image.fill(QColor(80, 90, 110))
    canvas = _RoundtripCanvas(image)
    controller = FeatureController(
        view=_FakeView(image),
        features_cache=canvas.features_map,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(10, 10)),
        InteractionMode.CREATE_FEATURE_LASSO,
    )
    for point in [QPointF(30, 10), QPointF(30, 30), QPointF(10, 30)]:
        assert controller.handle_mouse_move(
            _FakeMouseEvent(point),
            InteractionMode.CREATE_FEATURE_LASSO,
        )
    assert controller.handle_mouse_release(
        _FakeMouseEvent(QPointF(10, 30)),
        InteractionMode.CREATE_FEATURE_LASSO,
    )
    feature = next(iter(canvas.features_map.values()))
    manager = DataManager(canvas)
    canvas.data_manager = manager
    project_path = tmp_path / "lasso_feature_project.json"

    assert manager.save_annotations(str(project_path), project_name="LassoFeature")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_feature = saved_project["image_features"][0]
    asset_roles = {
        str(asset.get("role") or "") for asset in list(saved_feature.get("assets") or [])
    }
    assert saved_feature["geometry"]["type"] == "polyline"
    assert asset_roles >= {"source_crop", "mask", "preview"}
    for asset in list(saved_feature.get("assets") or []):
        assert (project_path.parent / asset["path"]).exists()

    load_canvas = _RoundtripCanvas(image)
    load_manager = DataManager(load_canvas)
    load_result = load_manager.load_annotations(str(project_path))
    loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded

    assert loaded is True
    loaded_feature = load_canvas.features_map[feature.id]
    assert loaded_feature.geometry is not None
    assert loaded_feature.geometry.type == "path"
    assert len(loaded_feature.geometry.points) >= 2


def test_element_controller_creates_rect_element_through_region_draft():
    elements = {}
    canvas = _FakeElementCanvas()
    graph = canvas.graph_manager
    controller = ElementController(
        view=_FakeView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    canvas.element_controller = controller
    started = []
    finished = []
    controller.creation_started.connect(started.append)
    controller.creation_finished.connect(finished.append)

    controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(5, 6)),
        InteractionMode.CREATE,
    )
    assert controller.region_draft is not None
    assert controller.region_draft.shape == "rect"
    controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(25, 36)),
        InteractionMode.CREATE,
    )
    assert controller.region_draft.bounds.width == 20
    assert controller.region_draft.bounds.height == 30
    controller.handle_mouse_release(
        _FakeMouseEvent(QPointF(25, 36)),
        InteractionMode.CREATE,
    )

    assert controller.region_draft is None
    element = elements["1"]
    assert element.name.startswith("Element_")
    assert (element.x1, element.y1, element.x2, element.y2) == (5, 6, 25, 36)
    assert getattr(element, "geometry_type") == "rect"
    assert started == ["element_rect"]
    assert finished == ["element_rect"]


def test_element_controller_creates_polygon_element_through_region_draft():
    elements = {}
    canvas = _FakeElementCanvas()
    graph = canvas.graph_manager
    controller = ElementController(
        view=_FakeView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    canvas.element_controller = controller
    started = []
    finished = []
    controller.creation_started.connect(started.append)
    controller.creation_finished.connect(finished.append)

    for point in [QPointF(10, 10), QPointF(30, 10), QPointF(20, 30)]:
        controller.handle_mouse_press(
            _FakeMouseEvent(point),
            InteractionMode.CREATE_POLYGON,
        )
    assert controller.region_draft is not None
    assert controller.region_draft.shape == "polygon"
    controller.finish_polygon_creation()

    assert controller.region_draft is None
    element = elements["1"]
    assert element.name.startswith("Element_")
    assert getattr(element, "geometry_type") == "polygon"
    assert getattr(element, "geometry_data") == [
        [10.0, 10.0],
        [30.0, 10.0],
        [20.0, 30.0],
    ]
    assert started == ["element_polygon"]
    assert finished == ["element_polygon"]


def test_element_controller_closes_polygon_from_region_draft_snap():
    elements = {}
    canvas = _FakeElementCanvas()
    graph = canvas.graph_manager
    controller = ElementController(
        view=_FakeView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    canvas.element_controller = controller

    for point in [QPointF(10, 10), QPointF(30, 10), QPointF(20, 30)]:
        controller.handle_mouse_press(
            _FakeMouseEvent(point),
            InteractionMode.CREATE_POLYGON,
        )
    controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(11, 11)),
        InteractionMode.CREATE_POLYGON,
    )
    assert controller.region_draft is not None
    assert controller.region_draft.is_close_requested(min_points=2)
    controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(11, 11)),
        InteractionMode.CREATE_POLYGON,
    )

    assert controller.region_draft is None
    element = elements["1"]
    assert element.geometry_v1.closed is True


def test_element_controller_creates_lasso_element_through_region_draft():
    elements = {}
    canvas = _FakeElementCanvas()
    graph = canvas.graph_manager
    controller = ElementController(
        view=_FakeView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    canvas.element_controller = controller
    started = []
    finished = []
    voice_requests = []
    controller.creation_started.connect(started.append)
    controller.creation_finished.connect(finished.append)
    controller.voice_annotation_requested.connect(voice_requests.append)

    controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(10, 10)),
        InteractionMode.CREATE_LASSO,
    )
    assert controller.region_draft is not None
    assert controller.region_draft.shape == "path"
    for point in [QPointF(30, 10), QPointF(20, 30)]:
        controller.handle_mouse_move(
            _FakeMouseEvent(point),
            InteractionMode.CREATE_LASSO,
        )
    controller.handle_mouse_release(
        _FakeMouseEvent(QPointF(20, 30)),
        InteractionMode.CREATE_LASSO,
    )

    assert controller.region_draft is None
    element = elements["1"]
    assert getattr(element, "geometry_type") == "path"
    assert len(getattr(element, "geometry_data")) >= 3
    assert started == ["element_lasso"]
    assert finished == ["element_lasso"]
    assert voice_requests == ["1"]


@pytest.mark.parametrize(
    "mode,route",
    (
        (InteractionMode.CREATE_DATASET_AREA_LASSO, "dataset_direct"),
        (
            InteractionMode.CREATE_ROI_DATASET_AREA_LASSO,
            "roi_result_to_dataset",
        ),
    ),
)
def test_dataset_lasso_is_a_closed_area_with_a_learning_handoff(mode, route):
    elements = {}
    canvas = _FakeElementCanvas()
    graph = canvas.graph_manager
    controller = ElementController(
        view=_FakeView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    canvas.element_controller = controller
    voice_requests = []
    controller.voice_annotation_requested.connect(voice_requests.append)

    controller.handle_mouse_press(_FakeMouseEvent(QPointF(10, 10)), mode)
    for point in (QPointF(30, 10), QPointF(25, 30), QPointF(12, 25)):
        controller.handle_mouse_move(_FakeMouseEvent(point), mode)
    controller.handle_mouse_release(_FakeMouseEvent(QPointF(12, 25)), mode)

    element = elements["1"]
    assert element.geometry_v1.kind.value == "polygon"
    assert element.geometry_v1.closed is True
    assert element.properties["learning_handoff"]["route"] == route
    assert voice_requests == []


def test_element_controller_rejects_invalid_magnetic_boundary_without_dragging():
    image = QImage(90, 80, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillRect(30, 8, 42, 64, QColor("white"))
    painter.end()
    elements = {}
    canvas = _FakeElementCanvas()
    _install_pixel_resolver(canvas, image)
    graph = canvas.graph_manager
    controller = ElementController(
        view=_FakeView(image),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=elements,
        main_window_logic=SimpleNamespace(settings_manager=_FakeSettingsManager()),
        canvas_controller=canvas,
    )
    canvas.element_controller = controller
    started = []
    finished = []
    controller.creation_started.connect(started.append)
    controller.creation_finished.connect(finished.append)

    controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(29, 12)),
        InteractionMode.CREATE_MAGNETIC_LASSO,
    )
    controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(36, 60)),
        InteractionMode.CREATE_MAGNETIC_LASSO,
    )
    assert controller.region_draft.source.value == "magnetic_lasso"
    controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(36, 60)),
        InteractionMode.CREATE_MAGNETIC_LASSO,
    )
    controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(70, 70)),
        InteractionMode.CREATE_MAGNETIC_LASSO,
    )
    controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(70, 70)),
        InteractionMode.CREATE_MAGNETIC_LASSO,
    )
    controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(29, 12)),
        InteractionMode.CREATE_MAGNETIC_LASSO,
    )

    assert controller.magnetic_lasso_session is not None
    assert controller.finish_magnetic_lasso_creation(confirmed=True)
    assert elements == {}
    assert started == ["element_lasso"]
    assert finished == ["element_lasso"]


def test_feature_controller_creates_lasso_feature_with_polygon_geometry():
    features = {}
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(10, 10)),
        InteractionMode.CREATE_FEATURE_LASSO,
    )
    assert controller.region_draft is not None
    assert controller.region_draft.shape == "path"
    for point in [QPointF(30, 10), QPointF(20, 30)]:
        assert controller.handle_mouse_move(
            _FakeMouseEvent(point),
            InteractionMode.CREATE_FEATURE_LASSO,
        )
    assert controller.region_draft_payload()["points"] == (
        (10.0, 10.0),
        (30.0, 10.0),
        (20.0, 30.0),
    )
    assert controller.handle_mouse_release(
        _FakeMouseEvent(QPointF(20, 30)),
        InteractionMode.CREATE_FEATURE_LASSO,
    )
    assert controller.region_draft is None

    feature = next(iter(features.values()))
    assert feature.kind == FeatureKind.REGION
    assert feature.geometry is not None
    assert feature.geometry.type == "path"
    assert len(feature.geometry.points) >= 3
    assert canvas.selected_feature_id == feature.id
    assert canvas.selection_subject.kind == SelectionSubjectKind.FEATURE
    assert canvas.selection_subject.id == feature.id
    assert canvas.voice_annotation_requested_on_canvas.values == [(feature.id,)]


def test_feature_controller_creates_magnetic_lasso_feature_and_supports_undo():
    image = QImage(90, 80, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillRect(30, 8, 42, 64, QColor("white"))
    painter.end()
    features = {}
    canvas = _FakeCanvas()
    _install_pixel_resolver(canvas, image)
    controller = FeatureController(
        view=_FakeView(image),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(29, 12)),
        InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    )
    assert controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(36, 60)),
        InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    )
    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(36, 60)),
        InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    )
    assert controller.undo_magnetic_lasso_anchor()
    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(36, 60)),
        InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    )
    assert controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(70, 70)),
        InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    )
    assert controller.handle_mouse_press(
        _FakeMouseEvent(QPointF(70, 70)),
        InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    )
    assert controller.handle_mouse_move(
        _FakeMouseEvent(QPointF(29, 12)),
        InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    )

    assert controller.finish_magnetic_lasso_creation() is True
    assert features == {}
    assert controller.finish_magnetic_lasso_creation(confirmed=True) is False
    assert features == {}


def test_feature_controller_creates_match_from_feature_and_requests_voice():
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.PATTERN,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 10, "y": 20, "w": 30, "h": 40},
            ),
            target_point=FeaturePoint(25, 40),
        )
    }
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    match_id = controller.create_match_from_feature("feat_region")

    assert match_id is not None
    match = canvas.feature_matches_map[match_id]
    assert match.feature_id == "feat_region"
    assert match.kind == "pattern_match"
    assert match.bbox == {"x": 10, "y": 20, "w": 30, "h": 40}
    assert match.target_point is not None
    assert match.target_point.as_tuple() == (25, 40)
    assert canvas.selected_feature_match_id == match_id
    assert canvas.voice_annotation_requested_on_canvas.values == [(match_id,)]


def test_feature_controller_creates_match_from_selected_element():
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            ),
        )
    }
    canvas = _FakeCanvas()
    canvas.set_selection_subject(SelectionSubject.element("el_1"))
    canvas.elements_map = {
        "el_1": SimpleNamespace(x1=100, y1=200, width=50, height=20)
    }
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    match_id = controller.create_match_from_selected_element("feat_region")

    assert match_id is not None
    match = canvas.feature_matches_map[match_id]
    assert match.kind == "element_match"
    assert match.source == "selected_element"
    assert match.bbox == {"x": 100, "y": 200, "w": 50, "h": 20}
    assert match.target_point is not None
    assert match.target_point.as_tuple() == (125, 210)


def test_feature_controller_delete_selected_feature_removes_related_matches():
    features = {
        "feat_region": ImagePrimitiveFeature(
            id="feat_region",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            ),
        )
    }
    canvas = _FakeCanvas()
    canvas.selected_feature_id = "feat_region"
    canvas.selected_feature_match_id = "match_keep"
    canvas.feature_matches_map = {
        "match_keep": FeatureMatch(
            id="match_keep",
            feature_id="feat_region",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
        "match_other": FeatureMatch(
            id="match_other",
            feature_id="feat_other",
            bbox={"x": 10, "y": 10, "w": 4, "h": 4},
        ),
    }
    controller = FeatureController(
        view=_FakeView(),
        features_cache=features,
        canvas_controller=canvas,
        main_window_logic=None,
    )

    result = controller.delete_selected_feature()
    assert result.ok is True
    assert result.status == "ok"
    assert result.removed_match_ids == ("match_keep",)
    assert "feat_region" not in features
    assert "match_keep" not in canvas.feature_matches_map
    assert "match_other" in canvas.feature_matches_map
    assert canvas.selected_feature_match_id is None


def test_feature_controller_delete_match_returns_blocked_audit_result():
    feature = ImagePrimitiveFeature(
        id="feat_match_owner",
        kind=FeatureKind.REGION,
    )
    match = FeatureMatch(
        id="match_locked",
        feature_id=feature.id,
        kind="manual_match",
    )
    canvas = _FakeCanvas()
    canvas.feature_matches_map[match.id] = match
    canvas.locked_objects.add(("feature_match", match.id))
    controller = FeatureController(
        view=_FakeView(),
        features_cache={feature.id: feature},
        canvas_controller=canvas,
        main_window_logic=None,
    )

    result = controller.delete_match(match.id)

    assert result.ok is False
    assert result.status == "blocked"
    assert result.error == "object_locked"
    assert match.id in canvas.feature_matches_map
    assert canvas.feature_operation_history[-1]["status"] == "blocked"


def test_feature_controller_delete_feature_reports_relation_and_match_cascade():
    feature = ImagePrimitiveFeature(
        id="feat_cascade",
        kind=FeatureKind.REGION,
    )
    match = FeatureMatch(
        id="match_cascade",
        feature_id=feature.id,
        kind="manual_match",
    )
    edge = Edge(
        EdgeEndpoint.feature(feature.id),
        EdgeEndpoint.element("element_1"),
        edge_type=EdgeType.ASSOCIATION,
    )
    canvas = _FakeCanvas()
    canvas.selected_feature_id = feature.id
    canvas.feature_matches_map[match.id] = match
    canvas.edges_map[edge.id] = edge

    class _RelationService:
        def remove_edge(self, edge_id):
            return canvas.edges_map.pop(edge_id, None)

    canvas._relation_service = lambda: _RelationService()
    controller = FeatureController(
        view=_FakeView(),
        features_cache={feature.id: feature},
        canvas_controller=canvas,
        main_window_logic=None,
    )

    result = controller.delete_feature(feature.id)

    assert result.ok is True
    assert result.removed_relation_ids == (edge.id,)
    assert result.removed_match_ids == (match.id,)
    assert feature.id not in controller.features_cache
    assert edge.id not in canvas.edges_map
    assert match.id not in canvas.feature_matches_map
    assert canvas.feature_operation_history[-1] == result.as_dict()


def test_feature_lifecycle_history_is_bounded_to_one_hundred_entries():
    canvas = _FakeCanvas()
    controller = FeatureController(
        view=_FakeView(),
        features_cache={},
        canvas_controller=canvas,
        main_window_logic=None,
    )

    for index in range(105):
        result = controller.delete_match(f"missing_{index}")
        assert result.status == "failed"

    assert len(canvas.feature_operation_history) == 100
    assert canvas.feature_operation_history[0]["subject_id"] == "missing_5"
    assert canvas.feature_operation_history[-1]["subject_id"] == "missing_104"


def test_feature_operation_history_export_is_compact_and_bounded():
    history = [
        {
            "operation": "delete_feature",
            "subject_kind": "feature",
            "subject_id": f"feature_{index}",
            "ok": True,
            "status": "ok",
            "removed_relation_ids": [],
            "removed_match_ids": [],
            "error": "",
            "recorded_at": f"2026-07-02T12:00:{index:02d}+00:00",
            "internal_debug": "not_exported",
        }
        for index in range(25)
    ]
    history.insert(0, {"operation": "invalid"})

    compact = compact_feature_operation_history(history)

    assert len(compact) == 20
    assert compact[0]["subject_id"] == "feature_5"
    assert compact[-1]["subject_id"] == "feature_24"
    assert "internal_debug" not in compact[-1]


def test_save_profile_keeps_feature_output_profile():
    profile = normalize_save_profile(
        {
            "project_target_by_mode": {
                **get_default_save_profile().project_target_by_mode,
                "gui_automation": "internal",
            },
            "feature_output_profile": {
                "mode": "automation",
                "coordinate_space": "canvas_logical_px",
                "include_color_formats": ["hex"],
                "include_assets": False,
                "include_summary": True,
            },
        }
    )

    payload = save_profile_to_dict(profile)

    assert profile.feature_output_profile.mode == "automation"
    assert profile.feature_output_profile.coordinate_space == "canvas_logical_px"
    assert profile.feature_output_profile.include_color_formats == ("hex",)
    assert profile.feature_output_profile.include_assets is False
    assert payload["feature_output_profile"]["mode"] == "automation"
    assert payload["feature_output_profile"]["coordinate_space"] == "canvas_logical_px"
    assert payload["feature_output_profile"]["include_color_formats"] == ("hex",)


def test_feature_output_projection_modes():
    payload = {
        "id": "feat_1",
        "kind": "pattern",
        "name": "Submit",
        "description_human": "Use as the submit button anchor.",
        "geometry": {"type": "rect", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}},
        "color": {"rgb": [10, 20, 30], "hex": "#0A141E", "hsv": [210, 170, 30]},
        "summary": {"area_px": 12},
        "pattern": {"similarity": 0.8},
        "target_point": {"x": 2, "y": 3, "space": "screenshot_raw_px"},
        "assets": [
            {
                "kind": "crop",
                "role": "source_crop",
                "ref": "features/feat_1/source_crop.png",
                "path": "project_artifacts/features/feat_1/source_crop.png",
                "sha256": "abc123",
            }
        ],
        "owner_element_id": "el_1",
        "created_at": "2026-04-25T00:00:00Z",
    }
    capture_context = {
        "device_pixel_ratio": 2.0,
        "capture_origin": {"x": 100, "y": 200},
        "logical_window_rect": {"x": 10, "y": 20, "w": 400, "h": 300},
        "window_client_logical_rect": {"x": 12, "y": 28, "w": 380, "h": 260},
    }

    compact = project_image_primitive_feature_dict(
        payload,
        {
            "mode": "compact",
            "include_summary": False,
            "coordinate_space": "canvas_logical_px",
            "include_color_formats": ["hex"],
        },
        capture_context,
    )
    automation = project_image_primitive_feature_dict(
        payload,
        {
            "mode": "automation",
            "include_assets": False,
            "include_owner_links": False,
            "coordinate_space": "screen_physical_px",
            "include_color_formats": ["rgb"],
        },
        capture_context,
    )
    llm = project_image_primitive_feature_dict(
        payload,
        {
            "mode": "llm",
            "coordinate_space": "window_logical_px",
            "include_color_formats": ["hex"],
        },
        capture_context,
    )
    window_relative = project_image_primitive_feature_dict(
        payload,
        {
            "mode": "automation",
            "coordinate_space": "window_logical_px",
            "include_assets": False,
        },
        capture_context,
    )
    client_relative = project_image_primitive_feature_dict(
        payload,
        {
            "mode": "automation",
            "coordinate_space": "window_client_logical_px",
            "include_assets": False,
        },
        capture_context,
    )

    assert compact == {
        "id": "feat_1",
        "kind": "pattern",
        "name": "Submit",
        "description_human": "Use as the submit button anchor.",
        "geometry": {
            "type": "rect",
            "space": "canvas_logical_px",
            "units": "px",
            "origin": "top_left",
            "bbox": {"x": 1, "y": 2, "w": 3, "h": 4},
        },
        "coordinate_space": "canvas_logical_px",
        "coordinate_units": "px",
        "coordinate_origin": "top_left",
        "color": {"hex": "#0A141E"},
        "assets": [
            {
                "kind": "crop",
                "role": "source_crop",
                "ref": "features/feat_1/source_crop.png",
                "path": "project_artifacts/features/feat_1/source_crop.png",
                "sha256": "abc123",
            }
        ],
        "target_point": {
            "x": 2,
            "y": 3,
            "space": "canvas_logical_px",
            "units": "px",
            "origin": "top_left",
        },
    }
    assert "asset_ref" not in automation
    assert "asset_path" not in automation
    assert "asset_meta" not in automation
    assert "assets" not in automation
    assert "owner_element_id" not in automation
    assert automation["coordinate_space"] == "screen_physical_px"
    assert automation["coordinate_units"] == "px"
    assert automation["color"] == {"rgb": [10, 20, 30]}
    assert automation["target_point"] == {
        "x": 102,
        "y": 203,
        "space": "screen_physical_px",
        "units": "px",
        "origin": "top_left",
    }
    assert automation["geometry"]["bbox"] == {"x": 101, "y": 202, "w": 3, "h": 4}
    assert automation["pattern"]["similarity"] == 0.8
    assert automation["pattern"]["matcher"] == "opencv_template"
    assert automation["pattern"]["method"] == "TM_CCOEFF_NORMED"
    assert automation["pattern"]["min_score"] == 0.8
    assert automation["pattern"]["score_direction"] == "higher_is_better"
    assert llm["geometry"]["bbox"] == {"x": 40, "y": 81, "w": 2, "h": 2}
    assert llm["coordinate_space"] == "window_logical_px"
    assert llm["color"] == {"hex": "#0A141E"}
    assert llm["description"] == "Use as the submit button anchor."
    assert window_relative["target_point"] == {
        "x": 41,
        "y": 82,
        "space": "window_logical_px",
        "units": "px",
        "origin": "top_left",
    }
    assert client_relative["geometry"]["bbox"] == {"x": 38, "y": 73, "w": 2, "h": 2}
    assert client_relative["target_point"] == {
        "x": 39,
        "y": 74,
        "space": "window_client_logical_px",
        "units": "px",
        "origin": "top_left",
    }


def test_window_logical_feature_projection_roundtrips_to_screenshot_raw():
    payload = {
        "id": "feat_window",
        "kind": "pixel",
        "point": {"x": 41, "y": 82, "space": "window_logical_px"},
    }
    capture_context = {
        "device_pixel_ratio": 2.0,
        "capture_origin": {"x": 100, "y": 200},
        "logical_window_rect": {"x": 10, "y": 20, "w": 400, "h": 300},
    }

    projected = project_image_primitive_feature_dict(
        payload,
        {
            "mode": "automation",
            "coordinate_space": "screenshot_raw_px",
        },
        capture_context,
    )

    assert projected["point"] == {
        "x": 2,
        "y": 4,
        "space": "screenshot_raw_px",
        "units": "px",
        "origin": "top_left",
    }


def test_static_diff_feature_projection_modes_keep_diff_payload():
    payload = image_primitive_feature_to_dict(
        ImagePrimitiveFeature(
            id="feat_diff",
            kind=FeatureKind.STATIC_DIFF,
            name="State change",
            authoring_selector_mode="gui_automation",
            base_feature_id="feat_a",
            compare_feature_id="feat_b",
            diff={
                "algorithm": "abs_rgb_max_channel",
                "threshold": 16,
                "changed_pixels": 1,
                "diff_percent": 50.0,
                "size_policy": "min_overlap",
                "ignored_alpha": True,
            },
        )
    )

    compact = project_image_primitive_feature_dict(payload, {"mode": "compact"})
    automation = project_image_primitive_feature_dict(
        payload,
        {"mode": "automation"},
    )
    llm = project_image_primitive_feature_dict(payload, {"mode": "llm"})

    for projected in (compact, automation, llm):
        assert projected["authoring_selector_mode"] == "gui_automation"
        assert projected["base_feature_id"] == "feat_a"
        assert projected["compare_feature_id"] == "feat_b"
        assert projected["diff"]["diff_percent"] == 50.0
        assert projected["diff"]["algorithm"] == "abs_rgb_max_channel"
        assert projected["diff"]["size_policy"] == "min_overlap"
        assert projected["diff"]["ignored_alpha"] is True


def test_feature_artifact_layout_does_not_create_sidecar_json():
    layout = build_feature_artifact_layout(feature_id="feat_1", kind="pattern")

    assert layout.crop_ref.endswith("source_crop.png")
    assert layout.mask_ref.endswith("mask.png")
    assert layout.preview_ref.endswith("preview.png")
    assert not hasattr(layout, "summary_ref")


def test_feature_properties_widget_shows_asset_preview_tabs():
    widget = FeaturePropertiesWidget()
    widget.set_feature(
        ImagePrimitiveFeature(
            id="feat_preview",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            ),
        )
    )
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    widget.set_asset_previews(
        {
            "crop": {
                "image": image,
                "status": "live",
            }
        }
    )

    assert not widget.asset_group.isHidden()
    assert widget.asset_tabs.isTabEnabled(widget._asset_tab_indices["crop"])


def test_feature_properties_widget_lists_and_opens_relations():
    widget = FeaturePropertiesWidget()
    feature = ImagePrimitiveFeature(
        id="feat_relation",
        kind=FeatureKind.REGION,
    )
    edge = Edge(
        id="edge_feature_element",
        source=EdgeEndpoint.feature(feature.id),
        target=EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
    )
    selected_edges = []
    selected_endpoints = []
    widget.relation_selected.connect(selected_edges.append)
    widget.relation_endpoint_selected.connect(selected_endpoints.append)
    try:
        widget.set_feature(feature)
        widget.set_relations(feature.id, [edge])
        item = widget.relations_tree.topLevelItem(0)

        assert item.text(0) == "Исходящая"
        assert item.text(1) == "association"
        assert item.text(2) == "element:2"
        widget._on_relation_item_clicked(item, 0)
        widget.relation_open_button.click()
        widget.relation_endpoint_button.click()

        assert selected_edges == [edge.id]
        assert selected_endpoints == [SelectionSubject.element("2")]
    finally:
        widget.close()
        widget.deleteLater()


def test_feature_properties_widget_shows_owner_and_emits_owner_actions():
    widget = FeaturePropertiesWidget()
    attached = []
    detached = []
    widget.owner_attach_requested.connect(lambda: attached.append(True))
    widget.owner_detach_requested.connect(lambda: detached.append(True))
    try:
        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_owned",
                kind=FeatureKind.REGION,
                owner_element_id="element_1",
            )
        )

        assert widget.owner_label.text() == "element_1"
        assert widget.owner_attach_button.isEnabled()
        assert widget.owner_detach_button.isEnabled()

        widget.owner_attach_button.click()
        widget.owner_detach_button.click()

        assert attached == [True]
        assert detached == [True]

        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_unowned",
                kind=FeatureKind.REGION,
            )
        )

        assert widget.owner_label.text() == "Не задан"
        assert widget.owner_attach_button.isEnabled()
        assert not widget.owner_detach_button.isEnabled()
    finally:
        widget.close()
        widget.deleteLater()


def test_feature_properties_widget_shows_source_and_emits_source_actions():
    widget = FeaturePropertiesWidget()
    attached = []
    cleared = []
    widget.source_attach_current_requested.connect(lambda: attached.append(True))
    widget.source_clear_requested.connect(lambda: cleared.append(True))
    try:
        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_source",
                kind=FeatureKind.REGION,
                source={
                    "source_image_id": "shot_001",
                    "source_image_ref": "context/source_images/shot_001/full_image.png",
                    "source_image_sha256": "abcdef1234567890",
                },
            )
        )

        assert "id=shot_001" in widget.source_label.text()
        assert "sha256=abcdef123456" in widget.source_label.text()
        assert widget.source_attach_current_button.isEnabled()
        assert widget.source_clear_button.isEnabled()

        widget.source_attach_current_button.click()
        widget.source_clear_button.click()

        assert attached == [True]
        assert cleared == [True]

        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_no_source",
                kind=FeatureKind.REGION,
            )
        )

        assert widget.source_label.text() == "Не задан"
        assert widget.source_attach_current_button.isEnabled()
        assert not widget.source_clear_button.isEnabled()
    finally:
        widget.close()
        widget.deleteLater()


def test_validate_feature_reports_owner_relation_geometry_and_asset_issues():
    feature = ImagePrimitiveFeature(
        id="feat_broken",
        display_id="bad",
        kind=FeatureKind.PATTERN,
        owner_element_id="missing_owner",
        asset_meta={
            "crop": {
                "stale": True,
                "stale_reason": "geometry_moved",
            }
        },
    )
    relation = Edge(
        id="edge_dangling",
        source=EdgeEndpoint.feature(feature.id),
        target=EdgeEndpoint.element("missing_target"),
        edge_type=EdgeType.ASSOCIATION,
    )

    issues = validate_feature(
        feature,
        elements_map={},
        features_map={feature.id: feature},
        edges_map={relation.id: relation},
    )
    codes = {issue.code for issue in issues}

    assert "feature_owner_missing" in codes
    assert "feature_pattern_geometry_missing" in codes
    assert "feature_display_id_invalid" in codes
    assert "feature_asset_stale" in codes
    assert "feature_asset_ref_missing" in codes
    assert "feature_relation_endpoint_missing" in codes


def test_validate_feature_reports_asset_source_hash_and_bbox_mismatch():
    feature = ImagePrimitiveFeature(
        id="feat_asset_state",
        display_id=5,
        kind=FeatureKind.REGION,
        description_human="Region evidence",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 10, "y": 20, "w": 30, "h": 40},
        ),
        asset_meta={
            "crop": {
                "ref": "features/feat_asset_state/source_crop.png",
                "created_from_source_image_hash": "old-source",
                "bbox_at_capture": {"x": 1, "y": 2, "w": 3, "h": 4},
            },
            "preview": {
                "ref": "features/feat_asset_state/preview.png",
            },
        },
    )

    issues = validate_feature(
        feature,
        features_map={feature.id: feature},
        current_source_hash="current-source",
    )
    codes = {issue.code for issue in issues}

    assert "feature_asset_source_hash_mismatch" in codes
    assert "feature_asset_geometry_mismatch" in codes
    assert "feature_asset_source_hash_missing" in codes
    assert "feature_asset_source_bbox_missing" in codes


def test_validate_feature_reports_missing_source_snapshot():
    feature = ImagePrimitiveFeature(
        id="feat_source",
        display_id=7,
        kind=FeatureKind.REGION,
        description_human="Region evidence",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 10, "y": 20, "w": 30, "h": 40},
        ),
        source={
            "source_image_id": "shot_missing",
            "source_image_ref": "context/source_images/shot_missing/full_image.png",
            "source_image_sha256": "expected-hash",
        },
    )

    no_sources = validate_feature(
        feature,
        features_map={feature.id: feature},
        source_images=[],
    )
    missing_source = validate_feature(
        feature,
        features_map={feature.id: feature},
        source_images=[
            {
                "id": "shot_other",
                "path": "context/source_images/shot_other/full_image.png",
                "sha256": "other-hash",
            }
        ],
    )

    assert "feature_source_snapshot_missing" in {
        issue.code for issue in no_sources
    }
    assert "feature_source_image_missing" in {
        issue.code for issue in missing_source
    }


def test_validate_feature_reports_source_snapshot_hash_mismatch():
    feature = ImagePrimitiveFeature(
        id="feat_source_mismatch",
        display_id=8,
        kind=FeatureKind.REGION,
        description_human="Region evidence",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 10, "y": 20, "w": 30, "h": 40},
        ),
        source={
            "source_image_id": "shot_001",
            "source_image_sha256": "expected-hash",
        },
    )

    issues = validate_feature(
        feature,
        features_map={feature.id: feature},
        source_images=[
            {
                "id": "shot_001",
                "sha256": "actual-hash",
            }
        ],
    )

    assert "feature_source_image_hash_mismatch" in {
        issue.code for issue in issues
    }


def test_feature_properties_widget_lists_issues():
    widget = FeaturePropertiesWidget()
    try:
        issue_actions = []
        widget.issue_action_requested.connect(issue_actions.append)
        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_issues",
                kind=FeatureKind.REGION,
                asset_meta={
                    "crop": {"ref": "features/feat_issues/source_crop.png"},
                    "preview": {"ref": "features/feat_issues/preview.png"},
                },
            )
        )
        widget.set_issues(
            [
                FeatureIssue(
                    severity=FeatureIssueSeverity.ERROR,
                    code="feature_owner_missing",
                    details="owner_element_id=missing",
                )
            ]
        )

        assert not widget.issues_group.isHidden()
        item = widget.issues_tree.topLevelItem(0)
        assert item.text(0) == "error"
        assert item.text(1) == "feature_owner_missing"
        assert item.text(2) == "owner_element_id=missing"
        widget.issues_tree.setCurrentItem(item)
        assert not widget.issue_action_button.isEnabled()
        assert widget.issue_action_hint_label.text() == (
            "Автоматическое исправление недоступно для выбранной проблемы."
        )

        widget.set_issues(
            [
                FeatureIssue(
                    severity=FeatureIssueSeverity.WARNING,
                    code="feature_asset_stale",
                    details="asset stale",
                )
            ]
        )
        item = widget.issues_tree.topLevelItem(0)
        widget.issues_tree.setCurrentItem(item)
        assert widget.issue_action_button.isEnabled()
        hint = widget.issue_action_hint_label.text()
        assert hint.startswith("Действие: пересохранить артефакты выбранного признака.")
        assert "Slots: crop, preview" in hint
        assert "features/feat_issues/source_crop.png" in hint
        assert "features/feat_issues/preview.png" in hint
        widget.issue_action_button.click()
        assert issue_actions == ["feature_asset_stale"]

        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_source_issues",
                kind=FeatureKind.REGION,
                source={
                    "source_image_id": "shot_001",
                    "source_image_ref": "context/source_images/shot_001/full_image.png",
                    "source_image_sha256": "abcdef1234567890",
                },
            )
        )
        widget.set_issues(
            [
                FeatureIssue(
                    severity=FeatureIssueSeverity.ERROR,
                    code="feature_source_snapshot_missing",
                    details="source missing",
                )
            ]
        )
        assert widget.issue_action_button.isEnabled()
        hint = widget.issue_action_hint_label.text()
        assert hint.startswith("Действие: восстановить исходные изображения проекта.")
        assert "id=shot_001" in hint
        assert "ref=context/source_images/shot_001/full_image.png" in hint
        assert "sha256=abcdef123456" in hint
        assert widget.select_first_issue_code({"feature_asset_stale"}) is False

        widget.set_issues([])
        assert widget.issues_tree.topLevelItem(0).text(1) == "ok"
        assert not widget.issue_action_button.isEnabled()
        assert widget.issue_action_hint_label.text() == (
            "Выберите проблему для исправления."
        )
    finally:
        widget.close()
        widget.deleteLater()


def test_feature_properties_widget_selects_first_matching_issue_code():
    widget = FeaturePropertiesWidget()
    try:
        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_issues",
                kind=FeatureKind.REGION,
                asset_meta={
                    "crop": {"ref": "features/feat_issues/source_crop.png"},
                },
            )
        )
        widget.set_asset_previews(
            {
                "mask": {"ref": "features/feat_issues/mask.png"},
            }
        )
        widget.set_issues(
            [
                FeatureIssue(
                    severity=FeatureIssueSeverity.ERROR,
                    code="feature_source_snapshot_missing",
                    details="source missing",
                ),
                FeatureIssue(
                    severity=FeatureIssueSeverity.WARNING,
                    code="feature_asset_stale",
                    details="asset stale",
                ),
            ]
        )

        assert widget._selected_issue_code() == "feature_source_snapshot_missing"
        assert widget.select_first_issue_code({"feature_asset_stale"}) is True
        assert widget._selected_issue_code() == "feature_asset_stale"
        assert widget.issue_action_button.isEnabled()
        hint = widget.issue_action_hint_label.text()
        assert hint.startswith("Действие: пересохранить артефакты выбранного признака.")
        assert "Slots: crop, mask" in hint
        assert "features/feat_issues/source_crop.png" in hint
        assert "features/feat_issues/mask.png" in hint
    finally:
        widget.close()
        widget.deleteLater()


def test_feature_properties_widget_shows_repair_result_feedback():
    widget = FeaturePropertiesWidget()
    try:
        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_repair_result",
                kind=FeatureKind.REGION,
            )
        )
        widget.set_issues(
            [
                FeatureIssue(
                    severity=FeatureIssueSeverity.WARNING,
                    code="feature_asset_stale",
                    details="asset stale",
                )
            ]
        )

        widget.set_repair_result(
            {
                "ok": False,
                "error": "writer_failed",
                "artifact_refs": ["features/feat_repair_result/source_crop.png"],
                "report": {
                    "errors": [
                        {"message": "crop_write_failed"},
                    ],
                },
            },
            remaining_issues=[
                FeatureIssue(
                    severity=FeatureIssueSeverity.WARNING,
                    code="feature_asset_stale",
                    details="asset stale",
                )
            ],
        )

        text = widget.issue_action_result_label.text()
        assert not widget.issue_action_result_label.isHidden()
        assert widget.tr("Результат восстановления: {status}").format(status=widget.tr("error")) in text
        assert "Ошибка: writer_failed" in text
        assert "features/feat_repair_result/source_crop.png" in text
        assert "Ошибки записи: crop_write_failed" in text
        assert "Осталось проблем: 1" in text

        widget.set_issues([])
        assert "Осталось проблем: 0" in widget.issue_action_result_label.text()

        widget.set_feature(
            ImagePrimitiveFeature(
                id="feat_other",
                kind=FeatureKind.REGION,
            )
        )
        assert widget.issue_action_result_label.isHidden()
        assert not widget.issue_action_result_label.text()
    finally:
        widget.close()
        widget.deleteLater()


def test_feature_properties_widget_shows_mode_provenance_states():
    widget = FeaturePropertiesWidget()
    feature = ImagePrimitiveFeature(
        id="feat_mode",
        kind=FeatureKind.REGION,
        authoring_selector_mode="gui_automation",
    )
    try:
        widget.set_feature(feature, active_selector_mode="gui_automation")
        assert widget.authoring_mode_label.text() == "gui_automation"
        assert widget.mode_scope_label.text() == "Активный"

        widget.set_feature(feature, active_selector_mode="general")
        assert widget.mode_scope_label.text() == (
            "Другой режим (активный: general)"
        )

        feature.authoring_selector_mode = ""
        widget.set_feature(feature, active_selector_mode="general")
        assert widget.authoring_mode_label.text() == "Не задан"
        assert widget.mode_scope_label.text() == "Происхождение не задано"
    finally:
        widget.close()
        widget.deleteLater()


def test_validate_feature_reports_invalid_authoring_selector_mode():
    feature = ImagePrimitiveFeature(
        id="feat_invalid_mode",
        display_id="1",
        kind=FeatureKind.REGION,
        description_human="Mode provenance check.",
        authoring_selector_mode="unknown_mode",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
    )

    issues = validate_feature(
        feature,
        features_map={feature.id: feature},
    )

    assert "feature_authoring_selector_mode_invalid" in {
        issue.code for issue in issues
    }


def test_feature_assets_review_widget_lists_live_and_stale_assets():
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    widget = FeatureAssetsReviewWidget()
    feature = ImagePrimitiveFeature(
        id="feat_review",
        kind=FeatureKind.PATTERN,
        name="Review anchor",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
        asset_ref="features/feat_review/source_crop.png",
        asset_meta={
            "crop": {
                "ref": "features/feat_review/source_crop.png",
                "sha256": "abc123",
                "stale": True,
            }
        },
    )
    data_manager = SimpleNamespace(
        build_feature_asset_preview_bundle=lambda _feature: {"crop": image}
    )

    widget.set_features(
        {"feat_review": feature},
        data_manager=data_manager,
    )

    assert widget.assets_tree.topLevelItemCount() == 1
    item = widget.assets_tree.topLevelItem(0)
    assert item.text(0) == "Review anchor"
    assert item.text(2) == "Фрагмент"
    assert item.text(3) == "Устарел"
    assert "abc123" in widget.details_view.toPlainText()


def test_feature_assets_review_widget_remains_resizable_and_splitter_driven():
    widget = FeatureAssetsReviewWidget()
    try:
        widget.resize(640, 360)
        widget.show()
        _APP.processEvents()

        assert widget.width() == 640
        assert widget.main_splitter.count() == 2
        assert widget.main_splitter.childrenCollapsible() is False
        assert widget.main_splitter.widget(0) is widget.assets_tree
        assert widget.main_splitter.widget(1) is widget.preview_panel
        assert all(size > 0 for size in widget.main_splitter.sizes())
        assert widget.preview_splitter.count() == 2
        assert widget.preview_splitter.childrenCollapsible() is False
        assert widget.preview_splitter.widget(0) is widget.preview_label
        assert widget.preview_splitter.widget(1) is widget.details_view
        assert all(size > 0 for size in widget.preview_splitter.sizes())

        widget.main_splitter.setSizes((150, 450))
        narrow_tree = widget.assets_tree.width()
        widget.main_splitter.setSizes((450, 150))
        wide_tree = widget.assets_tree.width()
        assert wide_tree > narrow_tree

        widget.preview_splitter.setSizes((60, 180))
        compact_preview = widget.preview_label.height()
        widget.preview_splitter.setSizes((180, 60))
        expanded_preview = widget.preview_label.height()
        assert expanded_preview > compact_preview
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_feature_assets_review_widget_reads_assets_envelope_without_legacy_refs():
    widget = FeatureAssetsReviewWidget()
    feature = image_primitive_feature_from_dict(
        {
            "id": "feat_envelope_review",
            "kind": "pattern",
            "name": "Envelope anchor",
            "assets": [
                {
                    "kind": "crop",
                    "role": "source_crop",
                    "ref": "features/feat_envelope_review/source_crop.png",
                    "sha256": "asset-sha",
                    "lifecycle": {
                        "stale": True,
                        "stale_reason": "geometry_moved",
                    },
                }
            ],
        }
    )

    widget.set_features({"feat_envelope_review": feature})

    assert widget.assets_tree.topLevelItemCount() == 1
    item = widget.assets_tree.topLevelItem(0)
    assert item.text(0) == "Envelope anchor"
    assert item.text(2) == "Фрагмент"
    assert item.text(3) == "Устарел"
    assert item.text(4) == "features/feat_envelope_review/source_crop.png"
    assert "asset-sha" in widget.details_view.toPlainText()
    assert "Геометрия перемещена" in widget.details_view.toPlainText()


def test_feature_assets_review_widget_emits_asset_actions(tmp_path):
    asset_path = tmp_path / "source_crop.png"
    asset_path.write_bytes(b"png")
    widget = FeatureAssetsReviewWidget()
    feature = ImagePrimitiveFeature(
        id="feat_actions",
        kind=FeatureKind.PATTERN,
        name="Action anchor",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
        asset_ref="features/feat_actions/source_crop.png",
        asset_meta={
            "crop": {
                "ref": "features/feat_actions/source_crop.png",
                "path": str(asset_path),
                "stale": True,
                "stale_reason": "geometry_resized",
            }
        },
    )
    widget.set_features({"feat_actions": feature})
    payload = widget._item_payloads[id(widget.assets_tree.topLevelItem(0))]
    payload["path"] = str(asset_path)
    widget.assets_tree.setCurrentItem(widget.assets_tree.topLevelItem(0))
    widget._on_selection_changed()

    opened = []
    resaved = []
    widget.open_asset_requested.connect(opened.append)
    widget.resave_feature_assets_requested.connect(resaved.append)

    widget.open_button.click()
    widget.resave_button.click()

    assert opened == [str(asset_path)]
    assert resaved == ["feat_actions"]
    assert "Размер геометрии изменён" in widget.details_view.toPlainText()


def test_feature_assets_review_widget_detects_hash_bbox_repair_candidates():
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    widget = FeatureAssetsReviewWidget()
    feature = ImagePrimitiveFeature(
        id="feat_problem",
        kind=FeatureKind.REGION,
        name="Problem asset",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
        asset_ref="features/feat_problem/source_crop.png",
        asset_meta={
            "crop": {
                "ref": "features/feat_problem/source_crop.png",
                "created_from_source_image_hash": "old-source",
                "bbox_at_capture": {"x": 1, "y": 1, "w": 2, "h": 2},
            }
        },
    )
    data_manager = SimpleNamespace(
        build_feature_asset_preview_bundle=lambda _feature: {"crop": image},
        get_current_capture_context=lambda: {"source_image_hash": "current-source"},
    )
    emitted = []
    widget.resave_problem_feature_assets_requested.connect(emitted.append)

    widget.set_features(
        {"feat_problem": feature},
        data_manager=data_manager,
    )
    widget.resave_problem_button.click()

    assert widget.assets_tree.topLevelItem(0).text(3) == "Требует исправления"
    assert "исправить: 1" in widget.summary_label.text()
    assert "source hash не совпадает" in widget.details_view.toPlainText()
    assert "bbox_at_capture не совпадает" in widget.details_view.toPlainText()
    assert emitted == [["feat_problem"]]


def test_feature_assets_review_widget_emits_source_image_repair_request():
    widget = FeatureAssetsReviewWidget()
    emitted = []
    widget.refresh_source_images_requested.connect(lambda: emitted.append(True))
    try:
        widget.refresh_source_images_button.click()

        assert emitted == [True]
    finally:
        widget.close()
        widget.deleteLater()


def test_feature_assets_review_widget_retranslate_updates_empty_state_and_chrome():
    widget = FeatureAssetsReviewWidget()
    translator = _FeatureAssetsPrefixTranslator()
    _APP.installTranslator(translator)
    try:
        widget.set_features({})
        widget.retranslate_ui()

        assert widget.preview_label.text() == "translated:Нет изображения"
        assert widget.open_button.text() == "translated:Открыть файл"
        assert widget.resave_button.text() == "translated:Пересохранить"
        assert (
            widget.resave_problem_button.text()
            == "translated:Пересохранить проблемные"
        )
        assert (
            widget.refresh_source_images_button.text()
            == "translated:Восстановить исходник"
        )
        assert widget.refresh_button.text() == "translated:Обновить"
        assert widget.assets_tree.headerItem().text(0) == "translated:Признак"
        assert widget.assets_tree.headerItem().text(3) == "translated:Статус"
        assert widget.summary_label.text().startswith("translated:Артефакты:")
        assert (
            widget.details_view.toPlainText()
            == "translated:Нет артефактов признаков"
        )
    finally:
        _APP.removeTranslator(translator)
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_feature_assets_review_widget_retranslate_preserves_selected_asset():
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    widget = FeatureAssetsReviewWidget()
    feature = ImagePrimitiveFeature(
        id="feat_retranslate",
        kind=FeatureKind.REGION,
        name="Retranslate asset",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
        asset_ref="features/feat_retranslate/source_crop.png",
        mask_ref="features/feat_retranslate/mask.png",
        asset_meta={
            "crop": {
                "ref": "features/feat_retranslate/source_crop.png",
                "created_from_source_image_hash": "old-source",
                "bbox_at_capture": {"x": 1, "y": 1, "w": 2, "h": 2},
            },
            "mask": {
                "ref": "features/feat_retranslate/mask.png",
                "stale": True,
                "stale_reason": "geometry_moved",
            },
        },
    )
    data_manager = SimpleNamespace(
        build_feature_asset_preview_bundle=lambda _feature: {
            "crop": image,
            "mask": image,
        },
        get_current_capture_context=lambda: {"source_image_hash": "current-source"},
    )
    translator = _FeatureAssetsPrefixTranslator()
    try:
        widget.set_features(
            {"feat_retranslate": feature},
            data_manager=data_manager,
        )
        selected_item = widget.assets_tree.topLevelItem(1)
        widget.assets_tree.setCurrentItem(selected_item)
        assert widget.assets_tree.currentItem() is selected_item

        _APP.installTranslator(translator)
        widget.retranslate_ui()

        assert widget.assets_tree.currentItem() is selected_item
        assert selected_item.text(3) == "translated:Устарел"
        assert widget.summary_label.text().startswith("translated:Артефакты:")
        assert widget.details_view.toPlainText().startswith("translated:Устарел")
        assert (
            "translated:Геометрия перемещена"
            in widget.details_view.toPlainText()
        )

        crop_item = widget.assets_tree.topLevelItem(0)
        widget.assets_tree.setCurrentItem(crop_item)
        widget.retranslate_ui()
        assert widget.assets_tree.currentItem() is crop_item
        assert crop_item.text(3) == "translated:Требует исправления"
        assert (
            "translated:source hash не совпадает"
            in widget.details_view.toPlainText()
        )
        assert (
            "translated:bbox_at_capture не совпадает с геометрией"
            in widget.details_view.toPlainText()
        )
    finally:
        _APP.removeTranslator(translator)
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_data_manager_refresh_source_image_snapshots_updates_capture_context(tmp_path):
    image = QImage(5, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    canvas = SimpleNamespace(
        canvas_view=SimpleNamespace(base_pixmap=image),
        graph_manager=SimpleNamespace(),
        features_map={},
        feature_matches_map={},
        elements_map={},
        current_project_file_path=str(tmp_path / "project.json"),
    )
    manager = DataManager(canvas)

    result = manager.refresh_source_image_snapshots(str(tmp_path / "project.json"))
    context = manager.get_current_capture_context()
    source_images = list(result.source_images)

    assert result.ok is True
    assert bool(result) is True
    assert result.error == ""
    assert len(source_images) == 1
    assert len(result.source_image_hash) == 64
    assert context["source_image_hash"] == result.source_image_hash
    assert context["source_images"] == source_images
    assert context["primary_source_image_id"] == source_images[0]["id"]
    assert (tmp_path / source_images[0]["path"]).exists()


def test_source_image_snapshot_repair_is_one_reversible_project_command(tmp_path):
    image = QImage(5, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    graph_manager = GraphManager()
    service = ProjectUndoService(project_generation=1)
    canvas = SimpleNamespace(
        canvas_view=SimpleNamespace(base_pixmap=image),
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={},
        feature_matches_cache={},
        markup_groups_cache={},
        edges_map=graph_manager.edge_objects,
        features_map={},
        feature_matches_map={},
        elements_map=graph_manager.elements,
        hidden_element_ids=set(),
        hidden_feature_ids=set(),
        hidden_edge_ids=set(),
        locked_canvas_objects=set(),
        tree_modules_registry=[],
        feature_operation_history=[],
        selected_feature_id=None,
        selected_feature_match_id=None,
        selected_edge_id=None,
        current_project_file_path=str(tmp_path / "project.json"),
        main_window_logic=SimpleNamespace(project_undo_service=service),
        update_view=lambda: None,
    )
    manager = DataManager(canvas)

    result = manager.refresh_source_image_snapshots(str(tmp_path / "project.json"))
    source_path = tmp_path / result.source_images[0]["path"]
    after_context = manager.get_current_capture_context()

    assert result.ok is True
    assert service.stack.count() == 1
    assert source_path.exists()
    assert service.undo().ok
    assert not source_path.exists()
    assert manager.get_current_capture_context() == {}
    assert service.redo().ok
    assert source_path.exists()
    assert manager.get_current_capture_context() == after_context


def test_data_manager_refresh_feature_assets_rewrites_stale_assets(tmp_path):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    canvas = SimpleNamespace(
        canvas_view=SimpleNamespace(base_pixmap=image),
        graph_manager=SimpleNamespace(),
        main_window_logic=None,
        current_project_file_path=str(tmp_path / "project.json"),
    )
    manager = DataManager(canvas)
    feature = ImagePrimitiveFeature(
        id="feat_refresh",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
        ),
        asset_meta={
            "crop": {
                "ref": "features/feat_refresh__region/source_crop.png",
                "stale": True,
                "stale_reason": "geometry_moved",
            }
        },
    )

    result = manager.refresh_feature_assets(feature, str(tmp_path / "project.json"))

    assert result.ok is True
    assert bool(result) is True
    assert result.feature_id == "feat_refresh"
    assert len(result.source_image_hash) == 64
    assert result.error == ""
    assert set(result.artifact_refs) == {
        feature.asset_ref,
        feature.mask_ref,
        feature.preview_ref,
    }
    assert result.report["status"] == "ok"
    assert len(result.report["artifacts_written"]) == 3
    assert feature.asset_meta["crop"]["stale"] is False
    assert feature.asset_meta["mask"]["stale"] is False
    assert feature.asset_meta["preview"]["stale"] is False
    assert feature.asset_meta["crop"]["created_from_source_image_hash"] == (
        result.source_image_hash
    )
    assert feature.asset_meta["crop"]["bbox_at_capture"] == {
        "x": 0,
        "y": 0,
        "w": 4,
        "h": 4,
    }
    assert (tmp_path / "project_artifacts" / feature.asset_ref).exists()
    assert (tmp_path / "project_artifacts" / feature.mask_ref).exists()
    assert (tmp_path / "project_artifacts" / feature.preview_ref).exists()


def test_refresh_feature_assets_preserves_original_and_reuses_changes(tmp_path):
    from project_core.storage import ArtifactStore

    image = QImage(6, 6, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 40, 60))
    project = tmp_path / "project.json"
    canvas = SimpleNamespace(
        canvas_view=SimpleNamespace(base_pixmap=image), graph_manager=SimpleNamespace(),
        main_window_logic=None, current_project_file_path=str(project),
    )
    manager = DataManager(canvas)
    feature = ImagePrimitiveFeature(
        id="feat_versions", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(type="rect", bbox={"x": 0, "y": 0, "w": 4, "h": 4}),
    )
    assert manager.refresh_feature_assets(feature, str(project)).ok
    store = ArtifactStore(tmp_path / "project_artifacts")
    original, mask = feature.asset_ref, feature.mask_ref
    old_bytes = store.read_bytes(original)
    image.fill(QColor(200, 150, 100))
    assert manager.refresh_feature_assets(feature, str(project)).ok
    changed = feature.asset_ref
    assert changed != original and feature.mask_ref == mask
    assert store.read_bytes(changed) != old_bytes and store.read_bytes(original) == old_bytes
    assert manager.refresh_feature_assets(feature, str(project)).ok
    assert feature.asset_ref == changed and feature.mask_ref == mask


def test_data_manager_refresh_feature_assets_batch_reports_each_feature(tmp_path):
    image = QImage(6, 6, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    canvas = SimpleNamespace(
        canvas_view=SimpleNamespace(base_pixmap=image),
        graph_manager=SimpleNamespace(),
        main_window_logic=None,
        current_project_file_path=str(tmp_path / "project.json"),
    )
    manager = DataManager(canvas)
    features = [
        ImagePrimitiveFeature(
            id="feat_batch_a",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 3, "h": 3},
            ),
        ),
        ImagePrimitiveFeature(
            id="feat_batch_b",
            kind=FeatureKind.PATTERN,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 2, "y": 2, "w": 3, "h": 3},
            ),
        ),
    ]

    result = manager.refresh_feature_assets_batch(
        features,
        str(tmp_path / "project.json"),
    )

    assert result["status"] == "ok"
    assert result["total"] == 2
    assert result["ok_count"] == 2
    assert result["failed_count"] == 0
    assert {item["feature_id"] for item in result["results"]} == {
        "feat_batch_a",
        "feat_batch_b",
    }
    assert all(len(item["artifact_refs"]) == 3 for item in result["results"])


def test_feature_properties_widget_keeps_matches_section_visible_for_selected_feature():
    widget = FeaturePropertiesWidget()
    widget.set_feature(
        ImagePrimitiveFeature(
            id="feat_matches",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            ),
        )
    )
    widget.set_matches([])

    assert not widget.matches_group.isHidden()
    assert widget.match_create_button.isEnabled()
    assert widget.match_create_from_element_button.isEnabled()
