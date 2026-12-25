import base64
import json
from pathlib import Path

from settings_core.issues import get_settings_issue_reporter
from screen_selector.local_state_schema import (
    INFO_PANEL_DEFAULT_HEIGHTS,
    SELECTOR_LAYOUT_VERSION,
)
from screen_selector.local_state_service import (
    SelectorInfoPanelViewState,
    SelectorLocalStateService,
    SelectorWindowLayoutState,
    get_selector_local_state_path,
    SelectorCanvasWorkspaceState,
)
from screen_selector.selector.application.tool_preferences import ToolPreferences, ToolPreset


def test_selector_local_state_roundtrips_pixel_free_canvas_presentations(tmp_path):
    state_path = _selector_state_path(tmp_path)
    service = SelectorLocalStateService(str(state_path))
    descriptor = {
        "schema_version": 1,
        "presentation_id": "unresolved-artifact",
        "kind": "raster_artifact",
        "label": "Unresolved",
        "artifact_ref": "plugin://missing/result",
    }
    service.save_canvas_workspace_state(
        SelectorCanvasWorkspaceState(
            layout="split_vertical",
            splitter_sizes=(320, 480),
            splitter_sizes_by_path={
                "root": (320, 480),
                "root/0": (210, 590),
            },
            linked={"primary": True, "view_b": False},
            active_pane_id="view_b",
            presentation_descriptors=(descriptor,),
            assignments={"view_b": "unresolved-artifact"},
            display_modes={"primary": "result", "view_b": "inverted"},
            crop_source_mode="canonical_source",
            crop_source_modes={
                "primary": "active_pane",
                "view_b": "canonical_source",
            },
            evidence_tab="provenance",
            navigator_enabled=False,
            navigator_width=300,
            navigator_height=210,
        )
    )
    restored = service.load_canvas_workspace_state()
    assert restored.pane_order == ("primary", "view_b")
    assert restored.presentation_descriptors == (descriptor,)
    assert restored.splitter_sizes_by_path == {
        "root": (320, 480),
        "root/0": (210, 590),
    }
    assert restored.assignments["view_b"] == "unresolved-artifact"
    assert restored.display_modes == {"primary": "result", "view_b": "inverted"}
    assert restored.crop_source_mode == "canonical_source"
    assert restored.crop_source_modes == {
        "primary": "active_pane",
        "view_b": "canonical_source",
    }
    assert restored.navigator_enabled is False
    assert restored.navigator_width == 300
    assert restored.navigator_height == 210
    payload = state_path.read_text(encoding="utf-8").lower()
    assert "material_payload" not in payload
    assert "display_payload" not in payload


def test_selector_local_state_roundtrips_saved_pane_holes_and_order(tmp_path):
    service = SelectorLocalStateService(str(_selector_state_path(tmp_path)))
    service.save_canvas_workspace_state(
        SelectorCanvasWorkspaceState(
            layout="three_pane",
            pane_order=("primary", "view_d", "view_b"),
            active_pane_id="view_d",
            assignments={
                "primary": "source",
                "view_d": "segmentation",
                "view_b": "processed",
            },
        )
    )

    restored = service.load_canvas_workspace_state()

    assert restored.layout == "three_pane"
    assert restored.pane_order == ("primary", "view_d", "view_b")
    assert restored.active_pane_id == "view_d"
    assert restored.assignments == {
        "primary": "source",
        "view_d": "segmentation",
        "view_b": "processed",
    }


def test_selector_local_state_rejects_pixel_payload_in_canvas_descriptor(tmp_path):
    service = SelectorLocalStateService(str(_selector_state_path(tmp_path)))
    try:
        service.save_canvas_workspace_state(
            SelectorCanvasWorkspaceState(
                presentation_descriptors=({"presentation_id": "bad", "pixels": [1, 2]},),
            )
        )
    except (TypeError, ValueError):
        pass
    else:
        raise AssertionError("pixel payload must not be accepted in local state")


def test_selector_local_state_migrates_primary_pane_back_into_link_group(tmp_path):
    service = SelectorLocalStateService(str(_selector_state_path(tmp_path)))
    service.save_canvas_workspace_state(
        SelectorCanvasWorkspaceState(
            linked={"primary": False, "view_b": True, "view_c": False},
        )
    )

    restored = service.load_canvas_workspace_state()

    assert restored.linked == {
        "primary": True,
        "view_b": True,
        "view_c": False,
    }


def _selector_state_path(tmp_path):
    return tmp_path / "local_state" / "selector_layout.json"


def test_selector_local_state_service_roundtrips_layout_and_info_panel(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    service = SelectorLocalStateService()
    service.save_window_layout_state(
        SelectorWindowLayoutState(
            geometry=b"geometry",
            state=b"state",
            version=SELECTOR_LAYOUT_VERSION,
            tools_width=280,
            info_width=360,
            capture_height=240,
            info_tab="chat",
        )
    )
    service.save_info_panel_heights(
        {
            "tree": 300,
            "properties": 260,
            "image_series": 420,
        }
    )
    service.save_info_panel_view_state(
        SelectorInfoPanelViewState(
            active_tab="diagnostics",
            active_element_view_tab="tree",
            focused_element_id="42",
            focused_subject_kind="feature",
            focused_subject_id="feature-1",
            expanded_element_ids=("1", "2"),
            element_tree_column_widths=(210, 80),
        )
    )

    reloaded = SelectorLocalStateService()
    layout = reloaded.load_window_layout_state()
    heights = reloaded.load_info_panel_heights()
    view_state = reloaded.load_info_panel_view_state()

    assert get_selector_local_state_path() == str(_selector_state_path(tmp_path))
    assert layout.geometry == b"geometry"
    assert layout.state == b"state"
    assert layout.version == SELECTOR_LAYOUT_VERSION
    assert layout.tools_width == 280
    assert layout.info_width == 360
    assert layout.info_tab == "chat"
    assert layout.capture_height == 240
    assert heights == {
        "tree": 300,
        "properties": 260,
        "image_series": 420,
    }
    assert view_state == SelectorInfoPanelViewState(
        active_tab="diagnostics",
        active_element_view_tab="tree",
        focused_element_id="42",
        focused_subject_kind="feature",
        focused_subject_id="feature-1",
        expanded_element_ids=("1", "2"),
        element_tree_column_widths=(210, 80),
    )


def test_selector_local_state_service_reports_invalid_info_panel_height(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    reporter = get_settings_issue_reporter()
    reporter.clear()

    target = _selector_state_path(tmp_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "local_state": {
                    "selector": {
                        "info_panel": {
                            "tree_height": 10,
                            "properties_height": 200,
                            "image_series_height": 300,
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    try:
        heights = SelectorLocalStateService().load_info_panel_heights()

        assert heights["tree"] == INFO_PANEL_DEFAULT_HEIGHTS["tree"]
        assert any(
            issue.key == "local_state.selector.info_panel.tree_height"
            and issue.reason == "SettingsValidationError"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_selector_local_state_service_clears_invalid_encoded_layout_blob(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    reporter = get_settings_issue_reporter()
    reporter.clear()

    target = _selector_state_path(tmp_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "local_state": {
                    "selector": {
                        "layout": {
                            "geometry": "not-base64",
                            "state": base64.b64encode(b"valid-state").decode("ascii"),
                            "version": SELECTOR_LAYOUT_VERSION,
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    try:
        layout = SelectorLocalStateService().load_window_layout_state()
        payload = json.loads(target.read_text(encoding="utf-8"))

        assert layout.geometry is None
        assert layout.state == b"valid-state"
        assert "geometry" not in payload["local_state"]["selector"]["layout"]
        assert any(
            issue.key == "selector.layout.geometry_decode_failed"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_selector_local_state_service_roundtrips_tool_preferences(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    service = SelectorLocalStateService()
    payload = ToolPreferences()
    payload.record_activation(ToolPreset("create_polygon"))

    service.save_tool_preferences(payload.to_payload())

    assert SelectorLocalStateService().load_tool_preferences() == payload.to_payload()


def test_a_file_that_cannot_be_read_now_is_left_as_it_is(monkeypatch, tmp_path):
    """Every save reads the file first.

    A read refused for a moment (an antivirus, another Screph replacing the file) used to be
    taken for an empty state, and the save then replaced the window layout, the tool
    preferences and every other saved choice with the single value being saved.
    """
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    service = SelectorLocalStateService()
    preferences = ToolPreferences()
    preferences.record_activation(ToolPreset("create_polygon"))
    service.save_tool_preferences(preferences.to_payload())
    service.save_companion_enabled(True)
    path = Path(get_selector_local_state_path())
    with open(path, encoding="utf-8") as handle:
        saved = handle.read()
    held = {"on": True}
    real_open = Path.open

    def held_open(self, *args, **kwargs):
        if held["on"] and self == path:
            raise PermissionError(13, "The process cannot access the file")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", held_open)

    SelectorLocalStateService().save_companion_enabled(False)  # never read the file at all
    service.save_companion_enabled(False)  # read it before, cannot read it now

    with open(path, encoding="utf-8") as handle:
        assert handle.read() == saved

    held["on"] = False
    service.save_companion_enabled(False)

    restored = SelectorLocalStateService()
    assert restored.load_companion_enabled() is False
    assert restored.load_tool_preferences() == preferences.to_payload()


def test_a_file_that_cannot_be_understood_is_kept_beside_the_fresh_one(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    reporter = get_settings_issue_reporter()
    reporter.clear()
    path = Path(get_selector_local_state_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ broken json", encoding="utf-8")
    try:
        SelectorLocalStateService()

        assert json.loads(path.read_text(encoding="utf-8")) == {}
        assert Path(f"{path}.invalid").read_text(encoding="utf-8") == "{ broken json"
        assert any(issue.key == "selector.local_state.load" for issue in reporter.issues())
    finally:
        reporter.clear()
