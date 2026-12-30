"""Schema provider for selector local UI state."""

from __future__ import annotations

from typing import Any

from screen_selector.selector.domain.canvas_object_display import CanvasObjectDisplayMode
from screen_selector.selector.domain.companion_preferences import CompanionPreferences

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)
from screph_process.messages import translate


SELECTOR_LAYOUT_VERSION = 3
SELECTOR_DOCK_MIN_WIDTH = 80
SELECTOR_CAPTURE_MIN_HEIGHT = 120
INFO_PANEL_ACTIVE_TABS = frozenset(
    {"elements", "diagnostics", "image"}
)
from screen_selector.canvas_workspace_state_schema import (
    CANVAS_WORKSPACE_SCHEMA_VERSION,
)
INFO_PANEL_ELEMENT_VIEW_TABS = frozenset({"graph", "tree", "datasets"})
INFO_PANEL_FOCUSED_SUBJECT_KINDS = frozenset({"element", "feature", "edge"})

INFO_PANEL_DEFAULT_HEIGHTS: dict[str, int] = {
    # The graph tab spends about 130 px on its scope line and controls; the
    # former 220 px left a strip of roughly 60 px for the graph itself.
    "tree": 340,
    "properties": 190,
    "image_series": 260,
}

INFO_PANEL_MIN_HEIGHTS: dict[str, int] = {
    "tree": 90,
    "properties": 110,
    "image_series": 140,
}


def _optional_spec(
    key: str,
    value_type: type,
    *,
    default: Any = None,
    default_factory=None,
    validator=None,
    description: str = "",
) -> SettingSpec:
    kwargs = (
        {"default_factory": default_factory}
        if default_factory is not None
        else {"default": default}
    )
    return SettingSpec(
        key=key,
        value_type=(value_type, type(None)),
        validator=validator,
        scope=SettingsScope.LOCAL_STATE,
        owner="selector_local_state",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=description,
        **kwargs,
    )


def _minimum_validator(minimum: int):
    def _validate(value: int | None) -> bool:
        return value is None or int(value) >= int(minimum)

    return _validate


def _optional_string_in(allowed_values: frozenset[str]):
    def _validate(value: str | None) -> bool:
        return value is None or str(value) in allowed_values

    return _validate


def _string_list_validator(value: list | None) -> bool:
    return value is None or all(
        isinstance(item, str) and item.strip() == item and bool(item)
        for item in value
    )


def _non_negative_int_list_validator(value: list | None) -> bool:
    if value is None:
        return True
    for item in value:
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            return False
    return True


def _string_dict_validator(value: dict | None) -> bool:
    return value is None or all(
        isinstance(key, str) and isinstance(item, (str, bool))
        for key, item in value.items()
    )


def _splitter_size_state_validator(value: dict | None) -> bool:
    if value is None:
        return True
    return all(
        isinstance(path, str)
        and bool(path)
        and isinstance(sizes, list)
        and _non_negative_int_list_validator(sizes)
        for path, sizes in value.items()
    )


def _presentation_display_mode_dict_validator(value: dict | None) -> bool:
    allowed = {"result", "grayscale", "inverted", "false_color"}
    return value is None or all(
        isinstance(key, str) and isinstance(item, str) and item in allowed
        for key, item in value.items()
    )


def _crop_source_mode_dict_validator(value: dict | None) -> bool:
    allowed = {"active_pane", "canonical_source"}
    return value is None or all(
        isinstance(key, str) and isinstance(item, str) and item in allowed
        for key, item in value.items()
    )


_FORBIDDEN_PRESENTATION_KEYS = {
    "pixels", "payload", "raw_array", "material_payload", "display_payload",
    "qimage", "pixmap", "cvresult",
}


def _safe_descriptor_list_validator(value: list | None) -> bool:
    def safe(item) -> bool:
        if item is None or isinstance(item, (str, int, float, bool)):
            return True
        if isinstance(item, list):
            return all(safe(child) for child in item)
        if isinstance(item, dict):
            return all(
                isinstance(key, str)
                and key.lower() not in _FORBIDDEN_PRESENTATION_KEYS
                and safe(child)
                for key, child in item.items()
            )
        return False
    return value is None or (isinstance(value, list) and safe(value))


def _json_compatible_validator(value: dict | None) -> bool:
    def safe(item) -> bool:
        if item is None or isinstance(item, (str, int, float, bool)):
            return True
        if isinstance(item, list):
            return all(safe(child) for child in item)
        if isinstance(item, dict):
            return all(isinstance(key, str) and safe(child) for key, child in item.items())
        return False

    return value is None or (isinstance(value, dict) and safe(value))


def iter_selector_local_state_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = [
        _optional_spec(
            "local_state.selector.layout.geometry",
            str,
            description="Base64-encoded selector window geometry.",
        ),
        _optional_spec(
            "local_state.selector.layout.state",
            str,
            description="Base64-encoded selector dock layout state.",
        ),
        _optional_spec(
            "local_state.selector.layout.version",
            int,
            description="Selector layout version for stale-state detection.",
        ),
        _optional_spec(
            "local_state.selector.layout.tools_width",
            int,
            validator=_minimum_validator(SELECTOR_DOCK_MIN_WIDTH),
            description="Saved width for the tools dock.",
        ),
        _optional_spec(
            "local_state.selector.layout.info_width",
            int,
            validator=_minimum_validator(SELECTOR_DOCK_MIN_WIDTH),
            description="Saved width for the info dock.",
        ),
        _optional_spec(
            "local_state.selector.layout.info_tab",
            str,
            validator=_optional_string_in(frozenset({"information", "chat"})),
            description="Chosen top-level tab of the info dock: the properties of objects or the chat.",
        ),
        _optional_spec(
            "local_state.selector.layout.capture_height",
            int,
            validator=_minimum_validator(SELECTOR_CAPTURE_MIN_HEIGHT),
            description="Saved height for the capture dock.",
        ),
    ]
    for section, default_height in INFO_PANEL_DEFAULT_HEIGHTS.items():
        specs.append(
            _optional_spec(
                f"local_state.selector.info_panel.{section}_height",
                int,
                default=default_height,
                validator=_minimum_validator(INFO_PANEL_MIN_HEIGHTS[section]),
                description=f"Saved height for selector info-panel section {section}.",
            )
        )
    specs.extend(
        [
            _optional_spec(
                "local_state.selector.info_panel.active_tab",
                str,
                default="elements",
                validator=_optional_string_in(INFO_PANEL_ACTIVE_TABS),
                description="Last active top-level selector info-panel tab.",
            ),
            _optional_spec(
                "local_state.selector.info_panel.active_element_view_tab",
                str,
                default="graph",
                validator=_optional_string_in(INFO_PANEL_ELEMENT_VIEW_TABS),
                description="Last active selector element view tab.",
            ),
            _optional_spec(
                "local_state.selector.info_panel.focused_element_id",
                str,
                default=None,
                description="Last focused selector element id.",
            ),
            _optional_spec(
                "local_state.selector.info_panel.focused_subject_kind",
                str,
                default=None,
                validator=_optional_string_in(INFO_PANEL_FOCUSED_SUBJECT_KINDS),
                description="Last focused selector subject kind.",
            ),
            _optional_spec(
                "local_state.selector.info_panel.focused_subject_id",
                str,
                default=None,
                description="Last focused selector subject id.",
            ),
            _optional_spec(
                "local_state.selector.info_panel.expanded_element_ids",
                list,
                default_factory=list,
                validator=_string_list_validator,
                description="Expanded element ids in the selector tree.",
            ),
            _optional_spec(
                "local_state.selector.info_panel.element_tree_column_widths",
                list,
                default_factory=list,
                validator=_non_negative_int_list_validator,
                description="Element tree column widths.",
            ),
        ]
    )
    specs.extend(
        [
            _optional_spec(
                "local_state.selector.tools.preferences",
                dict,
                default_factory=dict,
                validator=_json_compatible_validator,
                description="Bounded machine-local Selector tool preferences.",
            ),
            _optional_spec(
                "local_state.selector.canvas.object_display_mode", str,
                default=CanvasObjectDisplayMode.CURRENT_IMAGE.value,
                validator=_optional_string_in(frozenset(CanvasObjectDisplayMode)),
                description="Show ordinary elements from the current, selected, or all images.",
            ),
            _optional_spec(
                "local_state.selector.canvas.markup_crop_view",
                dict,
                default_factory=dict,
                validator=_json_compatible_validator,
                description="Show images cropped to their markup: the switch for all images "
                            "and a bounded list of images pinned on Canvas.",
            ),
            _optional_spec(
                "local_state.selector.canvas.project_map_enabled", bool,
                default=True,
                description="Show the project map on Canvas (neighbouring frames, branches, links); "
                            "off keeps the plain one-image Canvas.",
            ),
            _optional_spec(
                "local_state.selector.canvas.project_map_appearance",
                dict,
                default_factory=dict,
                validator=_json_compatible_validator,
                description="How the project map on Canvas looks: link shape, layout, titles, "
                            "thumbnail size, halos (the map's gear).",
            ),
            _optional_spec(
                "local_state.selector.canvas.companion_enabled", bool,
                default=False,
                description=translate(
                    "SelectorMessages",
                    "Show the Screph robot on Canvas.",
                ),
            ),
            _optional_spec(
                "local_state.selector.canvas.companion_behavior", dict,
                default_factory=dict, validator=CompanionPreferences.valid,
                description="Agent preview, camera, light and gestures in this device's Selector.",
            ),
            _optional_spec(
                "local_state.selector.canvas.companion_input", str, default="text",
                validator=_optional_string_in(frozenset({"text", "voice"})),
                description="How an explicit click on the companion starts a message.",
            ),
            _optional_spec(
                "local_state.selector.canvas.companion_speak", bool, default=False,
                description="Read agent replies aloud while the conversation bubble is open.",
            ),
            _optional_spec(
                "local_state.selector.canvas.companion_memories", bool, default=True,
                description="Show recent messages alongside the open conversation.",
            ),
            _optional_spec(
                "local_state.selector.canvas.dataset_object_display_mode", str,
                default=CanvasObjectDisplayMode.CURRENT_IMAGE.value,
                validator=_optional_string_in(frozenset({
                    CanvasObjectDisplayMode.ALL, CanvasObjectDisplayMode.CURRENT_IMAGE,
                })),
                description="Show current/linked dataset objects or include all dataset images.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.schema_version", int,
                default=CANVAS_WORKSPACE_SCHEMA_VERSION,
                description="Version of the source-bound canvas workspace snapshot.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.canonical_source_ref", str,
                default="",
                description="Canonical source identity for restored presentation descriptors.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.layout", str,
                default="single",
                validator=_optional_string_in(frozenset({"single", "split_vertical", "split_horizontal", "three_pane", "grid_2x2"})),
                description="Canvas comparison workspace layout.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.splitter_sizes", list,
                default_factory=list, validator=_non_negative_int_list_validator,
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.splitter_sizes_by_path",
                dict,
                default_factory=dict,
                validator=_splitter_size_state_validator,
                description="Canvas splitter sizes keyed by structural layout path.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.linked", dict,
                default_factory=dict, validator=_string_dict_validator,
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.active_pane_id", str,
                default="primary",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.pane_order", list,
                default_factory=lambda: ["primary"],
                validator=_string_list_validator,
                description="Stable Canvas pane identities in placement order.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.labels", dict,
                default_factory=dict, validator=_string_dict_validator,
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.presentation_descriptors", list,
                default_factory=list, validator=_safe_descriptor_list_validator,
                description="Pixel-free presentation descriptors; unresolved entries are preserved.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.assignments", dict,
                default_factory=dict, validator=_string_dict_validator,
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.display_modes", dict,
                default_factory=dict,
                validator=_presentation_display_mode_dict_validator,
                description="Pane-local presentation visualization modes.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.crop_source_mode", str,
                default="active_pane",
                validator=_optional_string_in(
                    frozenset({"active_pane", "canonical_source"})
                ),
                description=(
                    "Pixel source for selection crops: active pane presentation "
                    "or canonical source image."
                ),
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.crop_source_modes", dict,
                default_factory=dict,
                validator=_crop_source_mode_dict_validator,
                description="Per-pane pixel source for selection crops.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.evidence_tab", str,
                default="summary",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.navigator_enabled", bool,
                default=True,
                description="Visibility preference for the canvas minimap.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.navigator_width", int,
                default=180,
                validator=lambda value: value is None or 120 <= int(value) <= 480,
                description="Saved width of the canvas minimap.",
            ),
            _optional_spec(
                "local_state.selector.canvas_workspace.navigator_height", int,
                default=120,
                validator=lambda value: value is None or 80 <= int(value) <= 320,
                description="Saved height of the canvas minimap.",
            ),
        ]
    )
    return tuple(specs)


def get_selector_local_state_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="selector_local_state",
        specs=iter_selector_local_state_specs(),
    )
