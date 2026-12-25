from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    MediaSourceSpec,
)
from screen_selector.capture.domain.project_timeline_state import (
    build_project_timeline_state,
    project_timeline_state_path,
    read_project_timeline_state,
    write_project_timeline_state,
)
from screen_selector.capture.domain.frame_bound_image_series_index import (
    FrameBoundImageSeriesCapture,
    FrameBoundImageSeriesIndex,
)
from screen_selector.selector.application.frame_bound_image_series_index_service import (
    read_frame_bound_image_series_index,
    write_frame_bound_image_series_index,
)
from screen_selector.selector.application.temporal_markup_service import (
    build_temporal_markup_project_ref,
    read_temporal_markup_bytes,
    temporal_markup_path,
)
from screen_selector.selector.project_io.file_ops import (
    ProjectFileOperationError,
    duplicate_project,
    rename_project,
    restore_autosave,
)
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.metadata_store import (
    ProjectMetadataStore,
    ProjectMetadataStoreError,
)
from screen_selector.selector.project_io.project_graph import (
    build_project_graph,
    export_graphml,
    export_project_graph_html,
    export_project_graph_json,
)
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.models import (
    PROJECT_KIND_AGENT_EXPORT,
    PROJECT_KIND_AUTOSAVE,
    PROJECT_KIND_CANONICAL,
    PROJECT_KIND_TREE_MODULE,
    PROJECT_KIND_UNKNOWN,
    PROJECT_STATUS_READY,
    ProjectEntry,
    ProjectScanResult,
)
from screen_selector.selector.project_io.scanner import ProjectScanner

pytestmark = pytest.mark.usefixtures("qapp")


def _project_payload(name: str, *, tree_modules=None) -> dict:
    return {
        "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"screph-test:{name}")),
            "name": name,
            "version": "0.1.0",
            "annotation_timestamp": "2026-06-04T00:00:00",
        },
        "artifact_root": f"{name}_artifacts",
        "temporal_markup": {
            "schema_version": "selector-temporal-markup-ref.v1",
            "state": "empty",
            "sidecar_schema_version": 2,
            "revision": 0,
        },
        "context": {},
        "source_images": [],
        "capture_context": {},
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "canvas_object_state": {
            "hidden_ids": {
                "element": [],
                "feature": [],
                "edge": [],
            },
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": layer_id, "visible": True, "opacity": 1.0}
                for layer_id in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        },
        "gui_elements": [
            {
                "id": "root",
                "uuid_val": "root-uuid",
                "name": "Root",
                "element_type": "generic",
                "bounding_box": {"x1": 0, "y1": 0, "width": 10, "height": 10},
                "geometry": {
                    "schema_version": "screph.geometry.v1",
                    "type": "rect",
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                    "bbox": {"x": 0, "y": 0, "w": 10, "h": 10},
                    "closed": True,
                    "geometry_revision": 0,
                    "source": {"revision": "capture:fixture@presentation:1"},
                },
                "parent_id": "",
                "children_ids": [],
                "image_series": [],
                "properties": {},
            }
        ],
        "image_features": [],
        "feature_matches": [],
        "edges": [],
        "save_profile": {},
        "timeline_selection": {},
        "regions": {},
        "metadata": {},
        "tree_modules": list(tree_modules or []),
    }


def _write_json(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_temporal_markup_reader_rejects_removed_v1_embedded_history(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    temporal_markup_path(project).write_text(
        json.dumps(
            {
                "json_role": "selector_temporal_markup",
                "schema_version": 1,
                "revision": 1,
                "tracks": [],
                "history": [],
                "redo": [],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Unsupported temporal markup schema"):
        read_temporal_markup_bytes(project)


def test_project_scanner_classifies_projects_and_agent_exports(tmp_path):
    root = tmp_path / "projects"
    project_path = _write_json(root / "demo1" / "demo1.json", _project_payload("demo1"))
    _write_json(
        root / "demo1" / "demo1.for_ai_agent.json",
        {
            "json_role": "for_ai_agent",
            "source_project": {"ref": "demo1.json"},
            "project_documents": {"canonical_project_ref": "demo1.json"},
        },
    )
    module_path = _write_json(
        root / "demo1" / "module.json",
        {"json_role": "tree_module", "module": {"name": "Root module"}},
    )

    result = ProjectScanner(root).scan()
    by_path = {Path(entry.path): entry for entry in result.entries}

    assert by_path[project_path].kind == PROJECT_KIND_CANONICAL
    assert by_path[project_path].can_open is True
    agent = by_path[root / "demo1" / "demo1.for_ai_agent.json"]
    assert agent.kind == PROJECT_KIND_AGENT_EXPORT
    assert agent.can_open is False
    assert Path(agent.open_path) == project_path
    assert by_path[module_path].kind == PROJECT_KIND_TREE_MODULE


def test_project_scanner_skips_known_non_project_json_paths(tmp_path):
    root = tmp_path / "projects"
    project_path = _write_json(root / "demo1" / "demo1.json", _project_payload("demo1"))
    ignored_paths = [
        root / "demo1" / ".vscode" / "settings.json",
        root / "demo1" / "codex_artifacts" / "bridge_state.json",
        root / "demo1" / "codex_artifacts" / "responses" / "response.bridge.json",
        root / "demo1" / "InputEmulationLibrary" / "input_emulation_settings.json",
        root / "demo1" / "demo1_artifacts" / "manifests" / "result_manifest.json",
        root / "demo1" / "demo1.timeline-state.json",
        root / "autosave" / "user_actions_20260601_010242_full.json",
    ]
    for ignored_path in ignored_paths:
        _write_json(ignored_path, {"anything": True})

    result = ProjectScanner(root).scan()
    scanned_paths = {Path(entry.path) for entry in result.entries}

    assert project_path in scanned_paths
    for ignored_path in ignored_paths:
        assert ignored_path not in scanned_paths


def test_project_scanner_does_not_validate_plain_json_as_canonical(tmp_path, caplog):
    root = tmp_path / "projects"
    path = _write_json(root / "legacy" / "project.json", {"plain": True})

    with caplog.at_level(
        "ERROR", logger="screen_selector.selector.persistence.project_package_reader"
    ):
        entry = ProjectScanner(root).entry_from_path(path)
        result = ProjectScanner(root).scan()

    assert entry.kind == PROJECT_KIND_UNKNOWN
    assert entry.issue == "json_without_project_markers"
    assert path not in {Path(item.path) for item in result.entries}
    assert "schema validation canonical project" not in caplog.text


def test_project_scanner_limit_counts_project_entries_after_skipping_plain_json(tmp_path):
    root = tmp_path / "projects"
    _write_json(root / "a.json", {"plain": True})
    _write_json(root / "b.json", {"plain": True})
    project_path = _write_json(root / "z_project.json", _project_payload("z"))

    result = ProjectScanner(root).scan(max_files=2)

    assert project_path in {Path(entry.path) for entry in result.entries}
    assert result.errors == ()
    assert result.has_more is False


def test_project_scanner_continues_after_a_page_of_plain_json(tmp_path):
    root = tmp_path / "projects"
    _write_json(root / "a.json", {"plain": True})
    _write_json(root / "b.json", {"plain": True})
    project_path = _write_json(root / "z_project.json", _project_payload("z"))

    scanner = ProjectScanner(root)
    first = scanner.scan(max_files=2, max_candidates=2)
    second = scanner.scan_next(max_files=2, max_candidates=2)

    assert first.entries == ()
    assert first.has_more is True
    assert first.next_offset == 2
    assert first.errors == ()
    assert project_path in {Path(entry.path) for entry in second.entries}
    assert second.has_more is False
    assert second.errors == ()


def test_project_scanner_continues_after_a_full_entry_page(tmp_path):
    root = tmp_path / "projects"
    _write_json(root / "a.json", _project_payload("a"))
    _write_json(root / "b.json", _project_payload("b"))

    scanner = ProjectScanner(root)
    first = scanner.scan(max_files=1)
    second = scanner.scan_next(max_files=1)

    assert len(first.entries) == 1
    assert first.has_more is True
    assert first.errors == ()
    assert len(second.entries) == 1
    assert second.entries[0].path != first.entries[0].path
    assert second.has_more is False
    assert second.errors == ()


def test_project_metadata_store_enriches_scanner_entries(tmp_path):
    root = tmp_path / "projects"
    project_path = _write_json(root / "main" / "main.json", _project_payload("main"))
    metadata_store = ProjectMetadataStore(tmp_path / "metadata.json")
    metadata_store.set_metadata(
        project_path,
        tags=["main", "Main", "automation"],
        notes="Primary automation fixture",
    )

    entry = ProjectScanner(root, metadata_store=metadata_store).entry_from_path(
        project_path
    )

    assert entry.tags == ("main", "automation")
    assert entry.notes == "Primary automation fixture"


def test_project_metadata_store_reports_corrupt_json(tmp_path):
    metadata_path = tmp_path / "metadata.json"
    metadata_path.write_text("[]", encoding="utf-8")
    metadata_store = ProjectMetadataStore(metadata_path)

    with pytest.raises(ProjectMetadataStoreError):
        metadata_store.metadata_for(tmp_path / "project.json")


def test_project_scanner_builds_nested_minimap_with_tree_modules(tmp_path):
    root = tmp_path / "projects"
    root_project = _write_json(
        root / "main" / "main.json",
        _project_payload(
            "main",
            tree_modules=[
                {
                    "name": "Checkout module",
                    "module_id": "checkout",
                    "root_element_id": "root",
                    "module_json_ref": "main_artifacts/modules/checkout/module.json",
                    "freshness": "fresh",
                }
            ],
        ),
    )
    _write_json(root / "main" / "child" / "child.json", _project_payload("child"))

    scanner = ProjectScanner(root)
    result = scanner.scan()
    root_entry = next(
        entry for entry in result.entries if Path(entry.path) == root_project
    )
    minimap = scanner.build_project_map(root_entry, result.entries)

    assert minimap.title == "main"
    child_titles = {child.title for child in minimap.children}
    assert "child" in child_titles
    assert "Checkout module" in child_titles


def test_project_history_store_records_deduplicated_recent_paths(tmp_path):
    store = ProjectHistoryStore(tmp_path / "history.json", max_entries=2)
    first = tmp_path / "a.json"
    second = tmp_path / "b.json"
    third = tmp_path / "c.json"

    store.record_project(first, "A")
    store.record_project(second, "B")
    store.record_project(first, "A2")
    store.record_project(third, "C")

    entries = store.entries()
    assert [Path(item["path"]).name for item in entries] == ["c.json", "a.json"]
    assert entries[1]["name"] == "A2"


def test_project_file_ops_duplicate_rename_and_restore_autosave(tmp_path):
    root = tmp_path / "projects"
    original = _write_json(root / "main" / "main.json", _project_payload("main"))
    frames_dir = original.parent / "frames"
    frames_dir.mkdir()
    frame_path = frames_dir / "frame_0001.png"
    frame_path.write_bytes(b"fake-png")
    source = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(frames_dir),
        frame_count=1,
        resolved_frame_paths=(str(frame_path),),
    )
    timeline_state = build_project_timeline_state(
        sources=[source],
        clips=[
            {
                "clip_id": source.clip_id,
                "asset_id": source.asset_id,
                "asset_revision_id": source.asset_revision_id,
                "source_path": source.path,
                "frame_count": 1,
            }
        ],
        frame_count=1,
        current_frame=0,
    )
    write_project_timeline_state(original, timeline_state)
    write_frame_bound_image_series_index(
        original,
        FrameBoundImageSeriesIndex().add_capture(
            "area-1",
            FrameBoundImageSeriesCapture(
                capture_id="capture-1",
                frame_index=0,
                image_series_entry_id="entry-1",
                bbox=(1, 2, 3, 4),
            ),
        ),
    )
    temporal_payload = {
        "json_role": "selector_temporal_markup",
        "schema_version": 2,
        "revision": 3,
        "tracks": [],
    }
    temporal_markup_path(original).write_text(
        json.dumps(temporal_payload),
        encoding="utf-8",
    )
    original_payload = json.loads(original.read_text(encoding="utf-8"))
    original_payload["temporal_markup"] = build_temporal_markup_project_ref(
        original,
        temporal_markup_path(original).read_bytes(),
    )
    original.write_text(
        json.dumps(original_payload),
        encoding="utf-8",
    )
    autosave = _write_json(
        root / "autosave" / "autosave_session.json",
        _project_payload("AutoSave Session"),
    )

    scanner = ProjectScanner(root, autosave_file=autosave)
    original_entry = scanner.entry_from_path(original)
    duplicate_path = Path(duplicate_project(original_entry, "main copy"))
    assert duplicate_path == root / "main copy" / "main copy.json"
    duplicate_payload = json.loads(duplicate_path.read_text(encoding="utf-8"))
    assert duplicate_payload["project_info"]["name"] == "main copy"
    assert (
        duplicate_payload["project_info"]["project_id"]
        != (original_payload["project_info"]["project_id"])
    )
    duplicate_project_id = duplicate_payload["project_info"]["project_id"]
    duplicate_state = read_project_timeline_state(duplicate_path)
    assert duplicate_state is not None
    assert duplicate_state.sources[0].path == str(
        (duplicate_path.parent / "frames").resolve()
    )
    assert project_timeline_state_path(duplicate_path).exists()
    assert temporal_markup_path(duplicate_path).read_text(encoding="utf-8") == (
        temporal_markup_path(original).read_text(encoding="utf-8")
    )
    duplicate_temporal_ref = json.loads(duplicate_path.read_text(encoding="utf-8"))[
        "temporal_markup"
    ]
    assert duplicate_temporal_ref["state"] == "present"
    assert duplicate_temporal_ref["revision"] == 3
    assert duplicate_temporal_ref["artifact_ref"] == (
        temporal_markup_path(duplicate_path).name
    )
    duplicate_index = read_frame_bound_image_series_index(duplicate_path)
    assert duplicate_index is not None
    assert duplicate_index.project_ref["path"] == str(duplicate_path.resolve())

    duplicate_entry = scanner.entry_from_path(duplicate_path)
    renamed_path = Path(rename_project(duplicate_entry, "renamed"))
    assert renamed_path == root / "renamed" / "renamed.json"
    assert not duplicate_path.exists()
    assert (
        json.loads(renamed_path.read_text(encoding="utf-8"))["project_info"][
            "project_id"
        ]
        == duplicate_project_id
    )
    renamed_state = read_project_timeline_state(renamed_path)
    assert renamed_state is not None
    assert renamed_state.sources[0].path == str(
        (renamed_path.parent / "frames").resolve()
    )
    assert project_timeline_state_path(renamed_path).exists()
    assert temporal_markup_path(renamed_path).exists()
    assert not temporal_markup_path(duplicate_path).exists()
    renamed_temporal_ref = json.loads(renamed_path.read_text(encoding="utf-8"))[
        "temporal_markup"
    ]
    assert renamed_temporal_ref["state"] == "present"
    assert renamed_temporal_ref["artifact_ref"] == (
        temporal_markup_path(renamed_path).name
    )
    renamed_index = read_frame_bound_image_series_index(renamed_path)
    assert renamed_index is not None
    assert renamed_index.project_ref["path"] == str(renamed_path.resolve())

    autosave_entry = scanner.entry_from_path(autosave)
    assert autosave_entry.kind == PROJECT_KIND_AUTOSAVE
    restored_path = Path(restore_autosave(autosave_entry, "restored", root))
    assert restored_path == root / "restored" / "restored.json"
    restored_payload = json.loads(restored_path.read_text(encoding="utf-8"))
    assert restored_payload["project_info"]["name"] == "restored"
    assert (
        restored_payload["project_info"]["project_id"]
        != (_project_payload("AutoSave Session")["project_info"]["project_id"])
    )
    # An autosave without a temporal aggregate must not acquire a stale
    # sidecar while it is restored into a regular project.
    assert not temporal_markup_path(restored_path).exists()
    assert (
        json.loads(restored_path.read_text(encoding="utf-8"))["temporal_markup"][
            "state"
        ]
        == "empty"
    )


@pytest.mark.parametrize("operation", [duplicate_project, rename_project])
def test_a_name_no_file_can_have_is_refused_and_changes_nothing(tmp_path, operation):
    original = _write_json(tmp_path / "main" / "main.json", _project_payload("main"))
    entry = ProjectScanner(tmp_path).entry_from_path(original)
    before = original.read_bytes(), sorted(tmp_path.rglob("*"))

    with pytest.raises(ProjectFileOperationError, match="знаки"):
        operation(entry, "a/b")

    assert (original.read_bytes(), sorted(tmp_path.rglob("*"))) == before


def test_project_scanner_marks_empty_autosave_as_not_openable(tmp_path):
    root = tmp_path / "projects"
    autosave = _project_payload("AutoSave Session")
    autosave["gui_elements"] = []
    path = _write_json(root / "autosave" / "autosave_session.json", autosave)

    entry = ProjectScanner(root, autosave_file=path).entry_from_path(path)

    assert entry.kind == PROJECT_KIND_AUTOSAVE
    assert entry.can_open is False
    assert entry.issue == "empty_project_domain"


def test_project_manager_dialog_constructs_project_lists(tmp_path):
    root = tmp_path / "projects"
    project_path = _write_json(root / "main" / "main.json", _project_payload("main"))
    metadata_store = ProjectMetadataStore(tmp_path / "metadata.json")
    metadata_store.set_metadata(
        project_path,
        tags=["ui"],
        notes="Dialog note",
    )
    history_store = ProjectHistoryStore(tmp_path / "history.json")
    history_store.record_project(project_path, "main", source="test")

    dialog = ProjectManagerDialog(
        default_project_dir=str(root),
        history_store=history_store,
        metadata_store=metadata_store,
    )

    try:
        assert dialog.tabs.count() == 3
        assert dialog.right_tabs.count() == 2
        assert dialog.right_tabs.widget(0) is dialog.map_tab
        assert dialog.right_tabs.widget(1) is dialog.details_tab
        assert dialog.projects_tree.model().rowCount() == 1
        assert dialog.history_tree.model().rowCount() == 1
        assert dialog.graph_tabs.count() == 2
        assert dialog.minimap.topLevelItemCount() == 1
        assert (
            dialog.projects_tree.contextMenuPolicy()
            == Qt.ContextMenuPolicy.CustomContextMenu
        )
        assert dialog.open_btn.text() == "Открыть"
        assert dialog.open_btn.isEnabled()
        assert dialog.tags_edit.text() == "ui"
        assert dialog.notes_edit.toPlainText() == "Dialog note"
    finally:
        dialog.close()


def test_project_manager_continues_scan_and_preserves_selection_on_refresh(
    tmp_path, monkeypatch
):
    root = tmp_path / "projects"
    root.mkdir()
    other_root = tmp_path / "other-projects"
    other_root.mkdir()
    first = ProjectEntry(
        path=str(root / "a.json"),
        name="a",
        kind=PROJECT_KIND_CANONICAL,
        status=PROJECT_STATUS_READY,
        elements_count=1,
    )
    second = ProjectEntry(
        path=str(root / "b.json"),
        name="b",
        kind=PROJECT_KIND_CANONICAL,
        status=PROJECT_STATUS_READY,
        elements_count=1,
    )
    third = ProjectEntry(
        path=str(other_root / "c.json"),
        name="c",
        kind=PROJECT_KIND_CANONICAL,
        status=PROJECT_STATUS_READY,
        elements_count=1,
    )

    def scan_first_page(scanner):
        if scanner.default_project_dir == other_root:
            return ProjectScanResult(str(other_root), (third,), total_candidates=1)
        return ProjectScanResult(
            str(root), (first,), next_offset=1, total_candidates=2
        )

    monkeypatch.setattr(ProjectScanner, "scan", scan_first_page)
    monkeypatch.setattr(
        ProjectScanner,
        "scan_next",
        lambda _self: ProjectScanResult(str(root), (second,), total_candidates=2),
    )
    monkeypatch.setattr(
        ProjectScanner, "entry_from_path", lambda _self, _path, **_kwargs: second
    )
    monkeypatch.setattr(ProjectScanner, "history_entries", lambda _self, _store: (second,))
    # Isolate list selection from the graph and project-file detail projections.
    monkeypatch.setattr(
        ProjectManagerDialog,
        "_set_current_entry",
        lambda self, entry: setattr(self, "_current_entry", entry),
    )
    dialog = ProjectManagerDialog(
        default_project_dir=str(root),
        history_store=ProjectHistoryStore(tmp_path / "history.json"),
        metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"),
    )
    try:
        assert dialog._scan_result.has_more is True
        assert dialog._scan_result.errors == ()
        assert dialog.load_more_btn.isHidden() is False
        assert dialog.watch_status_label.text() == "Проверено файлов: 1 из 2"

        dialog.load_more_btn.click()

        projects_model = dialog.projects_tree.model()
        dialog.projects_tree.setCurrentIndex(projects_model.index(1, 0))
        assert dialog._current_entry.path == second.path

        dialog.refresh()

        assert dialog._current_entry.path == second.path
        assert dialog._selected_tree is dialog.projects_tree
        assert len(dialog._scan_result.entries) == 2
        assert dialog._scan_result.has_more is True

        dialog.load_more_btn.click()

        assert len(dialog._scan_result.entries) == 2
        assert dialog._current_entry.path == second.path
        assert dialog._scan_result.has_more is False
        assert dialog.load_more_btn.isHidden() is True

        history_model = dialog.history_tree.model()
        dialog.history_tree.setCurrentIndex(history_model.index(0, 0))
        assert dialog._selected_tree is dialog.history_tree

        dialog.refresh()

        assert dialog._current_entry.path == second.path
        assert dialog._selected_tree is dialog.history_tree

        dialog.root_dir_edit.setText(str(other_root))
        dialog.refresh()

        assert dialog._current_entry.path == third.path
        assert dialog._scan_result.root_dir == str(other_root)
        assert dialog._scan_result.has_more is False
        assert all(entry.path != second.path for entry in dialog._scan_result.entries)
    finally:
        dialog.close()


def test_project_manager_dialog_open_button_loads_selected_project(tmp_path):
    root = tmp_path / "projects"
    project_path = _write_json(root / "main" / "main.json", _project_payload("main"))
    opened_paths: list[str] = []

    dialog = ProjectManagerDialog(default_project_dir=str(root))
    dialog.set_operation_handlers(
        open_project=lambda path: opened_paths.append(path) or True,
        save_project=lambda _path: False,
    )

    try:
        assert dialog.open_btn.isEnabled()

        dialog.open_btn.click()

        assert opened_paths == [str(project_path)]
        assert dialog.result() == dialog.DialogCode.Accepted
    finally:
        dialog.close()


def test_project_manager_dialog_applies_owner_blocker_before_path_change(
    tmp_path,
) -> None:
    root = tmp_path / "projects"
    project_path = _write_json(root / "main" / "main.json", _project_payload("main"))
    dialog = ProjectManagerDialog(default_project_dir=str(root))
    dialog.set_operation_handlers(
        open_project=lambda _path: False,
        save_project=lambda _path: False,
        project_operation_blocker=lambda operation, path: (
            "active training"
            if operation == "rename" and path == str(project_path)
            else None
        ),
    )
    try:
        with pytest.raises(ProjectFileOperationError, match="active training"):
            dialog._require_project_operation_allowed("rename", str(project_path))
    finally:
        dialog.close()


def test_project_graph_exports_graphml_and_html(tmp_path):
    root = tmp_path / "projects"
    root_project = _write_json(
        root / "main" / "main.json",
        _project_payload(
            "main",
            tree_modules=[
                {
                    "name": "Checkout module",
                    "module_id": "checkout",
                    "root_element_id": "root",
                    "module_json_ref": "main_artifacts/modules/checkout/module.json",
                    "freshness": "fresh",
                }
            ],
        ),
    )
    _write_json(root / "main" / "child" / "child.json", _project_payload("child"))
    scanner = ProjectScanner(root)
    result = scanner.scan()
    selected = next(
        entry for entry in result.entries if Path(entry.path) == root_project
    )

    graph = build_project_graph(
        selected=selected,
        entries=result.entries,
        default_project_dir=str(root),
    )
    graphml = Path(export_graphml(graph, tmp_path / "graph.graphml"))
    html_path = Path(export_project_graph_html(graph, tmp_path / "graph.html"))
    json_path = Path(export_project_graph_json(graph, tmp_path / "graph.json"))

    assert graphml.exists()
    assert html_path.exists()
    assert json_path.exists()
    assert "Checkout module" in html_path.read_text(encoding="utf-8")
    exported = json.loads(json_path.read_text(encoding="utf-8"))
    assert exported["json_role"] == "screph_project_graph"
    assert exported["nodes"]
    assert exported["edges"]
    assert exported["cytoscape_elements"]
    assert any(node.kind == PROJECT_KIND_TREE_MODULE for node in graph.nodes)


def test_result_workspace_rename_duplicate_roundtrip_preserves_edited_code(tmp_path):
    from screen_selector.selector.persistence.result_project_adapter import (
        paths_for_result_project,
        prepare_source_project,
        rebuild_result_project,
    )
    from screen_selector.selector.persistence.project_location import (
        resolve_project_location,
    )

    paths = paths_for_result_project(tmp_path / "original", "original")
    prepare_source_project(paths, language_code="en_US")
    payload = _project_payload("original")
    paths.source_project_path.write_text(json.dumps(payload), encoding="utf-8")
    generated = paths.source_root / "main.py"
    generated.write_text("generated", encoding="utf-8")
    rebuild_result_project(paths, source_files=[generated], language_code="en_US")
    (paths.result_root / "main.py").write_text("user code", encoding="utf-8")
    (paths.result_root / ".venv").mkdir()
    scanner = ProjectScanner(tmp_path)
    scan = scanner.scan()
    entries = [item for item in scan.entries if item.kind == PROJECT_KIND_CANONICAL]
    assert len(entries) == 1
    renamed = Path(rename_project(entries[0], "renamed"))
    assert renamed.parent.name == "renamed"
    assert (renamed.parent / "main.py").read_text(encoding="utf-8") == "user code"
    copied = Path(duplicate_project(scanner.entry_from_path(renamed), "copy"))
    assert (copied.parent / "main.py").read_text(encoding="utf-8") == "user code"
    assert not (copied.parent / ".venv").exists()
    canonical = resolve_project_location(copied).canonical_path
    assert (
        json.loads(canonical.read_bytes())["project_info"]["project_id"]
        != payload["project_info"]["project_id"]
    )
    assert scanner.entry_from_path(copied).kind == PROJECT_KIND_CANONICAL
