from __future__ import annotations

import json

import pytest

from screen_selector.canvas_workspace_state_schema import (
    CANVAS_WORKSPACE_SCHEMA_VERSION,
    CanvasWorkspaceStateSchemaError,
    migrate_canvas_workspace_payload,
)
from screen_selector.local_state_service import SelectorLocalStateService


@pytest.mark.parametrize(
    "source_version",
    range(1, CANVAS_WORKSPACE_SCHEMA_VERSION + 1),
)
def test_every_supported_canvas_workspace_version_migrates_to_current(
    source_version: int,
) -> None:
    result = migrate_canvas_workspace_payload(
        {
            "schema_version": source_version,
            "layout": "split_vertical",
            "splitter_sizes": [320, 480],
            "linked": {"primary": False, "view_b": True},
            "active_pane_id": "view_b",
            "labels": {"view_b": "B"},
        }
    )

    assert result.payload["schema_version"] == CANVAS_WORKSPACE_SCHEMA_VERSION
    assert result.payload["layout"] == "split_vertical"
    assert result.payload["active_pane_id"] == "view_b"
    assert result.payload["linked"] == {"primary": True, "view_b": True}
    assert len(result.issues) == CANVAS_WORKSPACE_SCHEMA_VERSION - source_version
    assert result.payload["presentation_descriptors"] == []
    assert result.payload["splitter_sizes_by_path"] == {}
    assert result.payload["pane_order"] == ["primary", "view_b"]


def test_canvas_workspace_migration_rejects_future_and_invalid_payloads() -> None:
    with pytest.raises(CanvasWorkspaceStateSchemaError) as future:
        migrate_canvas_workspace_payload(
            {"schema_version": CANVAS_WORKSPACE_SCHEMA_VERSION + 1}
        )
    assert future.value.code == "canvas_state_schema_version_future"

    with pytest.raises(CanvasWorkspaceStateSchemaError) as invalid:
        migrate_canvas_workspace_payload(
            {
                "schema_version": CANVAS_WORKSPACE_SCHEMA_VERSION,
                "layout": "three_panes_magic",
            }
        )
    assert invalid.value.code == "canvas_state_layout_invalid"

    with pytest.raises(CanvasWorkspaceStateSchemaError) as mismatch:
        migrate_canvas_workspace_payload(
            {
                "schema_version": CANVAS_WORKSPACE_SCHEMA_VERSION,
                "layout": "three_pane",
                "pane_order": ["primary", "view_d"],
            }
        )
    assert mismatch.value.code == "canvas_state_pane_order_layout_mismatch"


def test_current_schema_preserves_independent_secondary_identity_order() -> None:
    result = migrate_canvas_workspace_payload(
        {
            "schema_version": CANVAS_WORKSPACE_SCHEMA_VERSION,
            "layout": "three_pane",
            "pane_order": ["primary", "view_d", "view_b"],
            "active_pane_id": "view_d",
            "assignments": {
                "primary": "source",
                "view_d": "segmentation",
                "view_b": "processed",
            },
        }
    )

    assert result.issues == ()
    assert result.payload["pane_order"] == ["primary", "view_d", "view_b"]
    assert result.payload["active_pane_id"] == "view_d"
    assert result.payload["assignments"]["view_d"] == "segmentation"


def test_local_state_service_migrates_before_building_workspace_dto(tmp_path) -> None:
    target = tmp_path / "selector_layout.json"
    target.write_text(
        json.dumps(
            {
                "local_state": {
                    "selector": {
                        "canvas_workspace": {
                            "schema_version": 1,
                            "layout": "split_horizontal",
                            "splitter_sizes": [250, 750],
                            "linked": {"primary": False, "view_b": True},
                            "active_pane_id": "view_b",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    service = SelectorLocalStateService(str(target))
    restored = service.load_canvas_workspace_state()

    assert restored.schema_version == CANVAS_WORKSPACE_SCHEMA_VERSION
    assert restored.layout == "split_horizontal"
    assert restored.linked == {"primary": True, "view_b": True}
    assert restored.splitter_sizes == (250, 750)
    assert service.canvas_workspace_issues[0].code == "canvas_state_migrated_v1_to_v2"
    assert service.canvas_workspace_issues[-1].code == "canvas_state_migrated_v7_to_v8"


def test_local_state_service_future_schema_fails_closed_to_safe_default(
    tmp_path,
) -> None:
    target = tmp_path / "selector_layout.json"
    target.write_text(
        json.dumps(
            {
                "local_state": {
                    "selector": {
                        "canvas_workspace": {
                            "schema_version": CANVAS_WORKSPACE_SCHEMA_VERSION + 1,
                            "layout": "grid_2x2",
                            "active_pane_id": "view_d",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    service = SelectorLocalStateService(str(target))
    restored = service.load_canvas_workspace_state()

    assert restored.layout == "single"
    assert restored.active_pane_id == "primary"
    assert restored.assignments == {}
    assert service.canvas_workspace_issues[0].code == (
        "canvas_state_schema_version_future"
    )
