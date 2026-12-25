from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen.navigation.contracts import ObjectCatalog, ObjectNode, ObjectRef
from screen_selector.selector.application.code_navigation import (
    SelectorNavigationAdapter,
    _DatasetVersionDialog,
)
from screen_selector.selector.application.code_navigation_catalog import (
    load_dataset_version_manifest,
    load_project_catalog,
)
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ScreenElement
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import (
    MainInfoPanelView,
)


PROJECT_ID = "00000000-0000-0000-0000-000000000123"


def _project_payload() -> dict:
    binding = {
        "format": "screph.canvas-dataset-binding.v1",
        "dataset_id": "dataset-1",
        "task_ref": "detection.axis_aligned_boxes.v1",
        "name": "Кнопки",
    }
    return {
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {"project_id": PROJECT_ID, "name": "Navigation"},
        "gui_elements": [
            {
                "id": "1",
                "uuid_val": "element-parent",
                "display_id": "1",
                "name": "Окно",
                "children_ids": ["2"],
            },
            {
                "id": "2",
                "uuid_val": "element-child",
                "display_id": "2",
                "name": "Кнопка",
                "parent_id": "1",
            },
            {
                "id": "3",
                "uuid_val": "dataset-area",
                "display_id": "3",
                "name": "Область датасета",
                "properties": {"learning_dataset": binding},
            },
        ],
        "image_features": [
            {
                "id": "feature-1",
                "kind": "pixel",
                "name": "Цвет",
                "owner_element_id": "2",
            }
        ],
        "edges": [
            {
                "id": "edge-1",
                "source": {"kind": "element", "id": "2"},
                "target": {"kind": "feature", "id": "feature-1"},
                "edge_type": "association",
                "description": "связь",
            }
        ],
    }


def test_saved_catalog_uses_owner_identity_and_canonical_hierarchy(tmp_path: Path):
    path = tmp_path / "project.json"
    path.write_text(json.dumps(_project_payload(), ensure_ascii=False), "utf-8")

    catalog = load_project_catalog(path)
    aliases = {
        alias: node for node in catalog.nodes for alias in node.aliases
    }

    assert catalog.project_id == PROJECT_ID
    assert aliases["gui_elements:2"].ref.object_id == "element-child"
    assert aliases["element:2"] is aliases["gui_elements:2"]
    assert aliases["gui_elements:2"].parent_key == aliases["gui_elements:1"].key
    assert aliases["feature:feature-1"].parent_key == aliases["gui_elements:2"].key
    assert aliases["gui_elements:3"].parent_key == aliases["dataset:dataset-1"].key
    assert set(aliases["edge:edge-1"].related_keys) == {
        aliases["gui_elements:2"].key,
        aliases["feature:feature-1"].key,
    }


def test_saved_catalog_exposes_exact_cv_run_and_output_aliases(tmp_path: Path):
    payload = _project_payload()
    payload["cv_result_manifest_path"] = "project_artifacts/result_manifest.json"
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
    manifest = tmp_path / "project_artifacts" / "result_manifest.json"
    manifest.parent.mkdir()
    manifest.write_text(
        json.dumps(
            {
                "json_role": "cv_result_manifest",
                "schema_version": 1,
                "selections": [
                    {
                        "selection_id": "selection-1",
                        "source_kind": "element_view",
                        "element_id": "2",
                    }
                ],
                "cv_runs": [
                    {
                        "run_id": "run-1",
                        "selection_id": "selection-1",
                        "run_kind": "segmentation",
                        "status": "completed",
                        "outputs": {
                            "assets": [
                                {
                                    "kind": "mask",
                                    "role": "standard_output",
                                    "artifact_ref": "cv/run-1/mask.png",
                                    "metadata": {"output_key": "mask_out"},
                                }
                            ]
                        },
                    }
                ],
            }
        ),
        "utf-8",
    )

    catalog = load_project_catalog(path)
    aliases = {alias: node for node in catalog.nodes for alias in node.aliases}

    run = aliases["run:run-1"]
    output = aliases["output:run-1:mask_out"]
    assert run.ref == ObjectRef(PROJECT_ID, "cv_run", "run-1")
    assert run.parent_key == aliases["gui_elements:2"].key
    assert json.loads(output.ref.object_id) == ["run-1", "mask_out"]
    assert output.parent_key == run.key
    assert output.can_reveal is False


class _Graph:
    def __init__(self, element):
        self.element = element

    def get_element_by_uuid(self, value):
        return self.element if self.element.uuid_val == value else None

    def get_element_by_id(self, value):
        return self.element if self.element.id == value else None


class _Canvas:
    def __init__(self, element):
        self.data_manager = SimpleNamespace(current_project_id=PROJECT_ID)
        self.current_project_file_path = None
        self.elements_map = {element.id: element}
        self.features_map = {}
        self.edges_map = {}
        self.selection_set = ("keep", "both")
        self.interaction_session = SimpleNamespace(gesture_pending=lambda: False)
        self.input_binding = SimpleNamespace(gesture_active=False)
        self._object_marquee_session = None
        self._geometry_edit_manager = SimpleNamespace(session=None)
        self.revealed = []

    def geometry_source_revision_token(self):
        return "source-1"

    def build_selection_context_token(self, _element_id=None):
        return SimpleNamespace(source_ref="source-ref", frame_ref="frame-ref")

    def update_view_for_selection(self, element_id):
        self.revealed.append(element_id)


class _Panel:
    def __init__(self):
        self.selected = []

    def update_for_new_selection(self, element_id):
        self.selected.append(element_id)


def _adapter_window(element):
    canvas = _Canvas(element)
    panel = _Panel()
    window = SimpleNamespace(
        canvas_controller=canvas,
        selection_manager=_Graph(element),
        info_panel_controller=panel,
        presentation_events=[],
    )
    window.show = lambda: window.presentation_events.append("show")
    window.raise_ = lambda: window.presentation_events.append("raise")
    window.activateWindow = lambda: window.presentation_events.append("activate")
    return SelectorNavigationAdapter(window), canvas, panel


def test_live_reveal_validates_uuid_and_preserves_selection_set():
    element = ScreenElement(
        0,
        0,
        10,
        10,
        id="7",
        uuid_val="element-uuid",
        properties={"geometry_source_revision": "source-1"},
    )
    adapter, canvas, panel = _adapter_window(element)
    before = canvas.selection_set

    outcome = adapter.reveal(ObjectRef(PROJECT_ID, "element", "element-uuid"))

    assert outcome.succeeded
    assert canvas.revealed == ["7"]
    assert panel.selected == ["7"]
    assert canvas.selection_set == before
    assert adapter.main_window.presentation_events == ["show", "raise", "activate"]
    assert adapter.reveal(ObjectRef(PROJECT_ID, "element", "missing")).status == "not_found"
    assert (
        adapter.reveal(ObjectRef("another-project", "element", "element-uuid")).status
        == "project_mismatch"
    )


def test_live_reveal_rejects_active_gesture_without_changing_selection():
    element = ScreenElement(0, 0, 10, 10, id="7", uuid_val="element-uuid")
    adapter, canvas, panel = _adapter_window(element)
    canvas.interaction_session = SimpleNamespace(gesture_pending=lambda: True)

    outcome = adapter.reveal(ObjectRef(PROJECT_ID, "element", "element-uuid"))

    assert outcome.status == "blocked"
    assert canvas.revealed == []
    assert panel.selected == []


def test_live_catalog_overlays_unsaved_graph_and_excludes_deleted_saved_markup(
    tmp_path: Path,
):
    path = tmp_path / "project.json"
    path.write_text(json.dumps(_project_payload(), ensure_ascii=False), "utf-8")
    live = ScreenElement(0, 0, 10, 10, id="9", uuid_val="live-element", name="Новое")
    adapter, canvas, _panel = _adapter_window(live)
    canvas.current_project_file_path = str(path)
    feature = ImagePrimitiveFeature(
        FeatureKind.PIXEL,
        id="live-feature",
        name="Новый признак",
        owner_element_id="9",
    )
    edge = Edge(
        EdgeEndpoint.element("9"),
        EdgeEndpoint.feature("live-feature"),
        id="live-edge",
    )
    canvas.features_map[feature.id] = feature
    canvas.edges_map[edge.id] = edge

    catalog = adapter.catalog()
    aliases = {alias: node for node in catalog.nodes for alias in node.aliases}

    assert aliases["gui_elements:9"].ref.object_id == "live-element"
    assert aliases["feature:live-feature"].parent_key == aliases["gui_elements:9"].key
    assert set(aliases["edge:live-edge"].related_keys) == {
        aliases["gui_elements:9"].key,
        aliases["feature:live-feature"].key,
    }
    assert "gui_elements:2" not in aliases


def test_missing_frozen_dataset_version_is_not_substituted_with_mutable_dataset():
    element = ScreenElement(0, 0, 10, 10, id="7", uuid_val="element-uuid")
    adapter, _canvas, _panel = _adapter_window(element)
    ref = ObjectRef(PROJECT_ID, "dataset_version", "version-1", "a" * 64)
    node = ObjectNode(ref, "version-1", can_reveal=False)
    adapter.catalog = lambda: ObjectCatalog(PROJECT_ID, (node,))

    outcome = adapter.reveal(ref)

    assert outcome.status == "not_found"


def test_exact_dataset_version_manifest_uses_owner_digest(tmp_path: Path):
    from project_core import ArtifactStore

    fixture = json.loads(
        Path("tests/fixtures/learning_foundation/contracts_v1.json").read_text("utf-8")
    )["dataset_version"]
    fixture["version_id"] = "version-exact"
    scope = tmp_path / "learning"
    artifacts_root = scope / "artifacts"
    artifacts_root.mkdir(parents=True)
    record = ArtifactStore(artifacts_root).write_json(
        "datasets/fixture/versions/version-exact/manifest.json",
        fixture,
        producer="test",
    )
    ref = ObjectRef(
        PROJECT_ID,
        "dataset_version",
        "version-exact",
        record.content_sha256,
    )

    manifest = load_dataset_version_manifest(PROJECT_ID, ref, scope_root=scope)

    assert manifest["version_id"] == "version-exact"


def test_dataset_version_card_is_read_only(qtbot):
    manifest = {
        "version_id": "version-exact",
        "dataset_id": "dataset-1",
        "task_ref": "detection.axis_aligned_boxes.v1",
        "created_at": "2026-09-22T10:00:00Z",
    }
    dialog = _DatasetVersionDialog(manifest)
    qtbot.addWidget(dialog)

    assert "version-exact" in dialog.windowTitle()
    assert dialog.manifest_view.isReadOnly()
    assert '"dataset_id": "dataset-1"' in dialog.manifest_view.toPlainText()


def test_info_panel_action_reports_dataset_subject(qtbot):
    controller = SimpleNamespace(current_selection_subject=None)
    panel = MainInfoPanelView(controller)
    qtbot.addWidget(panel)
    panel.dataset_areas._datasets = {"dataset-1": object()}
    panel.dataset_areas._active_dataset_key = "dataset-1"
    panel.element_tree_tabs.setCurrentWidget(panel.dataset_areas)
    received = []
    panel.code_navigation_requested.connect(received.append)

    panel.code_navigation_button.click()

    assert panel.code_navigation_button.objectName() == "infoPanelOpenLinkedCode"
    assert received == [("dataset", "dataset-1")]
