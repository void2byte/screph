"""Service layer for selector local UI state."""

from __future__ import annotations

import base64
import logging
import os
import shutil
from dataclasses import dataclass
from typing import Mapping

from settings_core import JsonSettingsStore, SettingsRegistry, SettingsService
from settings_core.stores import set_nested
from settings_modules.settings_fallback_notifier import (
    report_settings_default_fallback,
)
from utils.app_paths import get_runtime_file

from screen_selector.local_state_schema import (
    INFO_PANEL_DEFAULT_HEIGHTS,
    SELECTOR_LAYOUT_VERSION,
    get_selector_local_state_provider,
)
from screen_selector.canvas_workspace_state_schema import (
    CANVAS_WORKSPACE_SCHEMA_VERSION,
    CanvasWorkspaceStateIssue,
    CanvasWorkspaceStateSchemaError,
    migrate_canvas_workspace_payload,
)
from screen_selector.selector.domain.canvas_workspace_layout import (
    CanvasWorkspaceLayoutPolicy,
)
from screen_selector.selector.application.tool_preferences import ToolPreferences
from screen_selector.selector.domain.canvas_object_display import CanvasObjectDisplayMode
from screen_selector.selector.domain.companion_preferences import CompanionPreferences
from screph_process.messages import translate


logger = logging.getLogger(__name__)


LAYOUT_GEOMETRY_KEY = "local_state.selector.layout.geometry"
LAYOUT_STATE_KEY = "local_state.selector.layout.state"
LAYOUT_VERSION_KEY = "local_state.selector.layout.version"
LAYOUT_TOOLS_WIDTH_KEY = "local_state.selector.layout.tools_width"
LAYOUT_INFO_WIDTH_KEY = "local_state.selector.layout.info_width"
LAYOUT_INFO_TAB_KEY = "local_state.selector.layout.info_tab"
LAYOUT_CAPTURE_HEIGHT_KEY = "local_state.selector.layout.capture_height"

INFO_PANEL_HEIGHT_KEYS: dict[str, str] = {
    "tree": "local_state.selector.info_panel.tree_height",
    "properties": "local_state.selector.info_panel.properties_height",
    "image_series": "local_state.selector.info_panel.image_series_height",
}
INFO_PANEL_ACTIVE_TAB_KEY = "local_state.selector.info_panel.active_tab"
INFO_PANEL_ACTIVE_ELEMENT_VIEW_TAB_KEY = (
    "local_state.selector.info_panel.active_element_view_tab"
)
INFO_PANEL_FOCUSED_ELEMENT_ID_KEY = (
    "local_state.selector.info_panel.focused_element_id"
)
INFO_PANEL_FOCUSED_SUBJECT_KIND_KEY = (
    "local_state.selector.info_panel.focused_subject_kind"
)
INFO_PANEL_FOCUSED_SUBJECT_ID_KEY = (
    "local_state.selector.info_panel.focused_subject_id"
)
INFO_PANEL_EXPANDED_ELEMENT_IDS_KEY = (
    "local_state.selector.info_panel.expanded_element_ids"
)
INFO_PANEL_ELEMENT_TREE_COLUMN_WIDTHS_KEY = (
    "local_state.selector.info_panel.element_tree_column_widths"
)
CANVAS_WORKSPACE_PREFIX = "local_state.selector.canvas_workspace"
CANVAS_OBJECT_DISPLAY_MODE_KEY = "local_state.selector.canvas.object_display_mode"
CANVAS_DATASET_OBJECT_DISPLAY_MODE_KEY = "local_state.selector.canvas.dataset_object_display_mode"
CANVAS_MARKUP_CROP_VIEW_KEY = "local_state.selector.canvas.markup_crop_view"
CANVAS_PROJECT_MAP_ENABLED_KEY = "local_state.selector.canvas.project_map_enabled"
CANVAS_COMPANION_ENABLED_KEY = "local_state.selector.canvas.companion_enabled"
CANVAS_COMPANION_BEHAVIOR_KEY = "local_state.selector.canvas.companion_behavior"
CANVAS_COMPANION_INPUT_KEY = "local_state.selector.canvas.companion_input"
CANVAS_COMPANION_SPEAK_KEY = "local_state.selector.canvas.companion_speak"
CANVAS_COMPANION_MEMORIES_KEY = "local_state.selector.canvas.companion_memories"
CANVAS_PROJECT_MAP_APPEARANCE_KEY = "local_state.selector.canvas.project_map_appearance"
TOOLS_PREFERENCES_KEY = "local_state.selector.tools.preferences"
@dataclass(frozen=True)
class SelectorWindowLayoutState:
    geometry: bytes | None = None
    state: bytes | None = None
    version: int | None = None
    tools_width: int | None = None
    info_width: int | None = None
    capture_height: int | None = None
    info_tab: str | None = None

    def has_saved_layout_data(self) -> bool:
        return any(
            value is not None
            for value in (
                self.state,
                self.tools_width,
                self.info_width,
                self.capture_height,
            )
        )


@dataclass(frozen=True)
class SelectorInfoPanelViewState:
    active_tab: str = "elements"
    active_element_view_tab: str = "graph"
    focused_element_id: str | None = None
    focused_subject_kind: str | None = None
    focused_subject_id: str | None = None
    expanded_element_ids: tuple[str, ...] = ()
    element_tree_column_widths: tuple[int, ...] = ()


@dataclass(frozen=True)
class SelectorCanvasWorkspaceState:
    schema_version: int = CANVAS_WORKSPACE_SCHEMA_VERSION
    canonical_source_ref: str = ""
    layout: str = "single"
    splitter_sizes: tuple[int, ...] = ()
    splitter_sizes_by_path: Mapping[str, tuple[int, ...]] = None
    linked: Mapping[str, bool] = None
    active_pane_id: str = "primary"
    pane_order: tuple[str, ...] = ()
    labels: Mapping[str, str] = None
    presentation_descriptors: tuple[dict, ...] = ()
    assignments: Mapping[str, str] = None
    display_modes: Mapping[str, str] = None
    crop_source_mode: str = "active_pane"
    crop_source_modes: Mapping[str, str] = None
    evidence_tab: str = "summary"
    navigator_enabled: bool = True
    navigator_width: int = 180
    navigator_height: int = 120

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema_version", int(self.schema_version))
        linked = dict(self.linked or {})
        # Pane A is the canonical viewport anchor.  Older local snapshots could
        # persist it as unlinked and silently isolate A from linked B/C/D panes.
        linked["primary"] = True
        object.__setattr__(self, "linked", linked)
        object.__setattr__(
            self,
            "splitter_sizes_by_path",
            {
                str(path): tuple(int(value) for value in sizes)
                for path, sizes in dict(self.splitter_sizes_by_path or {}).items()
            },
        )
        object.__setattr__(self, "labels", dict(self.labels or {}))
        pane_order = tuple(str(pane_id) for pane_id in self.pane_order)
        if not pane_order:
            capacity = CanvasWorkspaceLayoutPolicy.capacity(self.layout) or 1
            pane_order = CanvasWorkspaceLayoutPolicy.pane_ids_for_capacity(
                capacity
            )
        object.__setattr__(
            self,
            "pane_order",
            pane_order,
        )
        object.__setattr__(self, "assignments", dict(self.assignments or {}))
        object.__setattr__(self, "display_modes", dict(self.display_modes or {}))
        object.__setattr__(
            self,
            "crop_source_mode",
            (
                str(self.crop_source_mode)
                if str(self.crop_source_mode) in {"active_pane", "canonical_source"}
                else "active_pane"
            ),
        )
        object.__setattr__(
            self,
            "crop_source_modes",
            {
                str(pane_id): str(mode)
                for pane_id, mode in dict(self.crop_source_modes or {}).items()
                if str(mode) in {"active_pane", "canonical_source"}
            },
        )


def get_selector_local_state_path() -> str:
    return os.fspath(get_runtime_file("local_state", "selector_layout.json"))


def build_selector_local_state_registry() -> SettingsRegistry:
    registry = SettingsRegistry()
    registry.register_provider(get_selector_local_state_provider())
    return registry


class SelectorLocalStateService:
    def __init__(self, store_path: str | None = None) -> None:
        self.store_path = store_path or get_selector_local_state_path()
        self.store = JsonSettingsStore(self.store_path)
        self.registry = build_selector_local_state_registry()
        self._settings = SettingsService(
            self.registry,
            self.store,
            auto_load=False,
        )
        self.canvas_workspace_issues: tuple[CanvasWorkspaceStateIssue, ...] = ()
        self._unreadable = False
        self.reload()

    def reload(self) -> None:
        try:
            loaded = self.store.load()
        except Exception as exc:
            cause = exc.__cause__
            if isinstance(cause, FileNotFoundError):
                loaded = {}  # removed between the existence check and the read: nothing saved
            elif isinstance(cause, OSError):
                # The file is there but cannot be read now: an antivirus or another Screph
                # holds it. Its content is unknown, not empty. Every save reads first, so
                # writing here replaced the window layout, tool preferences and every other
                # saved choice with the one value being saved. Keep what was read before
                # and do not write until the file can be read again.
                if not self._unreadable:
                    logger.warning("Selector local state cannot be read now and stays as it is: %s", exc)
                self._unreadable = True
                return
            else:
                report_settings_default_fallback(
                    key="selector.local_state.load",
                    message=(
                        translate(
                            "SelectorMessages",
                            "Не удалось загрузить локальное состояние селектора. Состояние "
                            "будет сброшено по умолчанию.",
                        )
                    ),
                    details=f"{self.store_path}: {exc}",
                )
                loaded = {}
                self._keep_invalid_copy()
                self._unreadable = False
                self._safe_save_raw(loaded)
        self._unreadable = False
        self._settings._data = dict(loaded or {})

    def _keep_invalid_copy(self) -> None:
        """Keep the file that could not be understood beside the fresh one."""
        try:
            shutil.copyfile(self.store_path, f"{self.store_path}.invalid")
        except OSError:
            logger.warning("Could not keep a copy of the invalid selector local state path=%s", self.store_path)

    def load_canvas_object_display_mode(self) -> CanvasObjectDisplayMode:
        self.reload()
        return CanvasObjectDisplayMode(
            self._settings.get(CANVAS_OBJECT_DISPLAY_MODE_KEY)
            or CanvasObjectDisplayMode.CURRENT_IMAGE.value
        )

    def save_canvas_object_display_mode(self, mode: CanvasObjectDisplayMode | str) -> None:
        value = CanvasObjectDisplayMode(mode).value
        self.reload()
        self._set_validated(CANVAS_OBJECT_DISPLAY_MODE_KEY, value)
        self._save_current()

    def load_canvas_dataset_object_display_mode(self) -> CanvasObjectDisplayMode:
        self.reload()
        return CanvasObjectDisplayMode(
            self._settings.get(CANVAS_DATASET_OBJECT_DISPLAY_MODE_KEY)
            or CanvasObjectDisplayMode.CURRENT_IMAGE.value
        )

    def save_canvas_dataset_object_display_mode(self, mode: CanvasObjectDisplayMode | str) -> None:
        value = CanvasObjectDisplayMode(mode).value
        self.reload()
        self._set_validated(CANVAS_DATASET_OBJECT_DISPLAY_MODE_KEY, value)
        self._save_current()

    def load_window_layout_state(self) -> SelectorWindowLayoutState:
        self.reload()

        geometry = self._decode_bytes(
            key=LAYOUT_GEOMETRY_KEY,
            payload=self._settings.get(LAYOUT_GEOMETRY_KEY),
            field_name="geometry",
        )
        state = self._decode_bytes(
            key=LAYOUT_STATE_KEY,
            payload=self._settings.get(LAYOUT_STATE_KEY),
            field_name="state",
        )

        return SelectorWindowLayoutState(
            geometry=geometry,
            state=state,
            version=self._settings.get(LAYOUT_VERSION_KEY),
            tools_width=self._settings.get(LAYOUT_TOOLS_WIDTH_KEY),
            info_width=self._settings.get(LAYOUT_INFO_WIDTH_KEY),
            capture_height=self._settings.get(LAYOUT_CAPTURE_HEIGHT_KEY),
            info_tab=self._settings.get(LAYOUT_INFO_TAB_KEY),
        )

    def save_window_layout_state(
        self,
        state: SelectorWindowLayoutState,
    ) -> None:
        self.reload()
        self._set_or_remove(LAYOUT_GEOMETRY_KEY, _encode_bytes(state.geometry))
        self._set_or_remove(LAYOUT_STATE_KEY, _encode_bytes(state.state))
        self._set_or_remove(LAYOUT_TOOLS_WIDTH_KEY, _optional_int(state.tools_width))
        self._set_or_remove(LAYOUT_INFO_WIDTH_KEY, _optional_int(state.info_width))
        self._set_or_remove(
            LAYOUT_CAPTURE_HEIGHT_KEY,
            _optional_int(state.capture_height),
        )
        self._set_or_remove(LAYOUT_INFO_TAB_KEY, state.info_tab)
        set_nested(
            self._settings._data,
            LAYOUT_VERSION_KEY,
            SELECTOR_LAYOUT_VERSION,
        )
        self._save_current()

    def clear_window_layout_state(self, *, keep_geometry: bool = True) -> None:
        self.reload()
        self._remove_key(LAYOUT_STATE_KEY)
        self._remove_key(LAYOUT_TOOLS_WIDTH_KEY)
        self._remove_key(LAYOUT_INFO_WIDTH_KEY)
        self._remove_key(LAYOUT_CAPTURE_HEIGHT_KEY)
        if not keep_geometry:
            self._remove_key(LAYOUT_GEOMETRY_KEY)
        set_nested(
            self._settings._data,
            LAYOUT_VERSION_KEY,
            SELECTOR_LAYOUT_VERSION,
        )
        self._save_current()

    def clear_window_layout_sizes(self) -> None:
        self.reload()
        self._remove_key(LAYOUT_TOOLS_WIDTH_KEY)
        self._remove_key(LAYOUT_INFO_WIDTH_KEY)
        self._remove_key(LAYOUT_CAPTURE_HEIGHT_KEY)
        set_nested(
            self._settings._data,
            LAYOUT_VERSION_KEY,
            SELECTOR_LAYOUT_VERSION,
        )
        self._save_current()

    def load_info_panel_heights(self) -> dict[str, int]:
        self.reload()
        return {
            section: int(self._settings.get(setting_key))
            for section, setting_key in INFO_PANEL_HEIGHT_KEYS.items()
        }

    def save_info_panel_heights(self, heights: Mapping[str, int]) -> None:
        self.reload()
        for section, setting_key in INFO_PANEL_HEIGHT_KEYS.items():
            value = heights.get(section, INFO_PANEL_DEFAULT_HEIGHTS[section])
            spec = self.registry.get(setting_key)
            if spec is None:
                raise KeyError(f"Unknown selector local-state key: {setting_key}")
            set_nested(self._settings._data, setting_key, spec.validate(int(value)))
        self._save_current()

    def load_info_panel_view_state(self) -> SelectorInfoPanelViewState:
        self.reload()
        focused_subject_kind = _optional_str(
            self._settings.get(INFO_PANEL_FOCUSED_SUBJECT_KIND_KEY)
        )
        focused_subject_id = _optional_str(
            self._settings.get(INFO_PANEL_FOCUSED_SUBJECT_ID_KEY)
        )
        focused_element_id = _optional_str(
            self._settings.get(INFO_PANEL_FOCUSED_ELEMENT_ID_KEY)
        )
        if focused_subject_kind is None and focused_element_id:
            focused_subject_kind = "element"
            focused_subject_id = focused_element_id
        return SelectorInfoPanelViewState(
            active_tab=str(self._settings.get(INFO_PANEL_ACTIVE_TAB_KEY) or "elements"),
            active_element_view_tab=str(
                self._settings.get(INFO_PANEL_ACTIVE_ELEMENT_VIEW_TAB_KEY) or "graph"
            ),
            focused_element_id=focused_element_id,
            focused_subject_kind=focused_subject_kind,
            focused_subject_id=focused_subject_id,
            expanded_element_ids=_string_tuple(
                self._settings.get(INFO_PANEL_EXPANDED_ELEMENT_IDS_KEY)
            ),
            element_tree_column_widths=_int_tuple(
                self._settings.get(INFO_PANEL_ELEMENT_TREE_COLUMN_WIDTHS_KEY)
            ),
        )

    def save_info_panel_view_state(
        self,
        state: SelectorInfoPanelViewState,
    ) -> None:
        self.reload()
        focused_subject_kind = _optional_str(state.focused_subject_kind)
        focused_subject_id = _optional_str(state.focused_subject_id)
        focused_element_id = _optional_str(state.focused_element_id)
        if focused_subject_kind is None and focused_element_id:
            focused_subject_kind = "element"
            focused_subject_id = focused_element_id
        self._set_validated(
            INFO_PANEL_ACTIVE_TAB_KEY,
            str(state.active_tab or "elements"),
        )
        self._set_validated(
            INFO_PANEL_ACTIVE_ELEMENT_VIEW_TAB_KEY,
            str(state.active_element_view_tab or "graph"),
        )
        self._set_validated(
            INFO_PANEL_FOCUSED_ELEMENT_ID_KEY,
            _optional_str(
                focused_element_id
                or (focused_subject_id if focused_subject_kind == "element" else None)
            ),
        )
        self._set_validated(
            INFO_PANEL_FOCUSED_SUBJECT_KIND_KEY,
            focused_subject_kind,
        )
        self._set_validated(
            INFO_PANEL_FOCUSED_SUBJECT_ID_KEY,
            focused_subject_id,
        )
        self._set_validated(
            INFO_PANEL_EXPANDED_ELEMENT_IDS_KEY,
            _string_list(state.expanded_element_ids),
        )
        self._set_validated(
            INFO_PANEL_ELEMENT_TREE_COLUMN_WIDTHS_KEY,
            _int_list(state.element_tree_column_widths),
        )
        self._save_current()

    def load_markup_crop_view(self) -> dict:
        """The stored choice "show images cropped to their markup" (may be empty)."""
        self.reload()
        value = self._settings.get(CANVAS_MARKUP_CROP_VIEW_KEY)
        return dict(value) if isinstance(value, dict) else {}

    def save_markup_crop_view(self, payload: dict) -> None:
        from screen_selector.selector.domain.markup_crop_view import MarkupCropChoices

        self.reload()
        self._set_validated(
            CANVAS_MARKUP_CROP_VIEW_KEY, MarkupCropChoices.from_payload(payload).to_payload())
        self._save_current()

    def load_project_map_enabled(self) -> bool:
        """Whether the project map is shown on Canvas (on unless the user turned it off)."""
        self.reload()
        value = self._settings.get(CANVAS_PROJECT_MAP_ENABLED_KEY)
        return True if value is None else bool(value)

    def save_project_map_enabled(self, enabled: bool) -> None:
        self.reload()
        self._set_validated(CANVAS_PROJECT_MAP_ENABLED_KEY, bool(enabled))
        self._save_current()

    def load_project_map_appearance(self) -> dict:
        """Stored look of the project map; the map validates each value itself."""
        self.reload()
        value = self._settings.get(CANVAS_PROJECT_MAP_APPEARANCE_KEY)
        return dict(value) if isinstance(value, dict) else {}

    def save_project_map_appearance(self, payload: dict) -> None:
        self.reload()
        self._set_validated(CANVAS_PROJECT_MAP_APPEARANCE_KEY, dict(payload))
        self._save_current()

    def load_companion_enabled(self) -> bool:
        self.reload()
        return bool(self._settings.get(CANVAS_COMPANION_ENABLED_KEY) or False)

    def save_companion_enabled(self, enabled: bool) -> None:
        self.reload()
        self._set_validated(CANVAS_COMPANION_ENABLED_KEY, bool(enabled))
        self._save_current()

    def load_companion_behavior(self) -> CompanionPreferences:
        self.reload()
        return CompanionPreferences(**self._settings.get(CANVAS_COMPANION_BEHAVIOR_KEY))

    def save_companion_behavior(self, choices: CompanionPreferences) -> None:
        self.reload()
        self._set_validated(CANVAS_COMPANION_BEHAVIOR_KEY, choices.payload())
        self._save_current()

    def load_companion_conversation(self) -> tuple[str, bool, bool]:
        self.reload()
        return (self._settings.get(CANVAS_COMPANION_INPUT_KEY),
                self._settings.get(CANVAS_COMPANION_SPEAK_KEY),
                self._settings.get(CANVAS_COMPANION_MEMORIES_KEY))

    def save_companion_conversation(self, method: str, speak: bool, memories: bool) -> None:
        self.reload()
        self._set_validated(CANVAS_COMPANION_INPUT_KEY, method)
        self._set_validated(CANVAS_COMPANION_SPEAK_KEY, speak)
        self._set_validated(CANVAS_COMPANION_MEMORIES_KEY, memories)
        self._save_current()

    def load_tool_preferences(self) -> dict:
        self.reload()
        return ToolPreferences.from_payload(
            self._settings.get(TOOLS_PREFERENCES_KEY) or {}
        ).to_payload()

    def save_tool_preferences(self, payload: dict) -> None:
        self.reload()
        normalized = ToolPreferences.from_payload(payload).to_payload()
        self._set_validated(TOOLS_PREFERENCES_KEY, normalized)
        self._save_current()

    def load_canvas_workspace_state(self) -> SelectorCanvasWorkspaceState:
        self.reload()
        get = self._settings.get
        raw = {
            "schema_version": get(f"{CANVAS_WORKSPACE_PREFIX}.schema_version"),
            "canonical_source_ref": get(
                f"{CANVAS_WORKSPACE_PREFIX}.canonical_source_ref"
            ),
            "layout": get(f"{CANVAS_WORKSPACE_PREFIX}.layout"),
            "splitter_sizes": get(f"{CANVAS_WORKSPACE_PREFIX}.splitter_sizes"),
            "splitter_sizes_by_path": get(
                f"{CANVAS_WORKSPACE_PREFIX}.splitter_sizes_by_path"
            ),
            "linked": get(f"{CANVAS_WORKSPACE_PREFIX}.linked"),
            "active_pane_id": get(
                f"{CANVAS_WORKSPACE_PREFIX}.active_pane_id"
            ),
            "pane_order": get(f"{CANVAS_WORKSPACE_PREFIX}.pane_order"),
            "labels": get(f"{CANVAS_WORKSPACE_PREFIX}.labels"),
            "presentation_descriptors": get(
                f"{CANVAS_WORKSPACE_PREFIX}.presentation_descriptors"
            ),
            "assignments": get(f"{CANVAS_WORKSPACE_PREFIX}.assignments"),
            "display_modes": get(f"{CANVAS_WORKSPACE_PREFIX}.display_modes"),
            "crop_source_mode": get(
                f"{CANVAS_WORKSPACE_PREFIX}.crop_source_mode"
            ),
            "crop_source_modes": get(
                f"{CANVAS_WORKSPACE_PREFIX}.crop_source_modes"
            ),
            "evidence_tab": get(f"{CANVAS_WORKSPACE_PREFIX}.evidence_tab"),
            "navigator_enabled": get(
                f"{CANVAS_WORKSPACE_PREFIX}.navigator_enabled"
            ),
            "navigator_width": get(
                f"{CANVAS_WORKSPACE_PREFIX}.navigator_width"
            ),
            "navigator_height": get(
                f"{CANVAS_WORKSPACE_PREFIX}.navigator_height"
            ),
        }
        try:
            migration = migrate_canvas_workspace_payload(raw)
        except CanvasWorkspaceStateSchemaError as exc:
            issue = CanvasWorkspaceStateIssue(
                code=exc.code,
                message=str(exc),
                source_version=exc.version,
            )
            self.canvas_workspace_issues = (issue,)
            report_settings_default_fallback(
                key=f"selector.canvas_workspace.{exc.code}",
                message=(
                    translate(
                        "SelectorMessages",
                        "Локальное состояние Canvas несовместимо. Будет использована "
                        "безопасная конфигурация по умолчанию.",
                    )
                ),
                details=str(exc),
            )
            migration = migrate_canvas_workspace_payload(
                {"schema_version": CANVAS_WORKSPACE_SCHEMA_VERSION}
            )
        else:
            self.canvas_workspace_issues = migration.issues
            if migration.issues:
                logger.info(
                    "Canvas workspace local state migrated: issues=%s",
                    tuple(issue.code for issue in migration.issues),
                )
        payload = migration.payload
        descriptors = payload["presentation_descriptors"]
        return SelectorCanvasWorkspaceState(
            schema_version=CANVAS_WORKSPACE_SCHEMA_VERSION,
            canonical_source_ref=str(payload["canonical_source_ref"] or ""),
            layout=str(payload["layout"]),
            splitter_sizes=_int_tuple(payload["splitter_sizes"]),
            splitter_sizes_by_path={
                str(path): _int_tuple(sizes)
                for path, sizes in dict(payload["splitter_sizes_by_path"]).items()
            },
            linked=dict(payload["linked"]),
            active_pane_id=str(payload["active_pane_id"] or "primary"),
            pane_order=tuple(str(pane_id) for pane_id in payload["pane_order"]),
            labels=dict(payload["labels"]),
            presentation_descriptors=tuple(dict(item) for item in descriptors),
            assignments=dict(payload["assignments"]),
            display_modes=dict(payload["display_modes"]),
            crop_source_mode=str(payload["crop_source_mode"]),
            crop_source_modes=dict(payload["crop_source_modes"]),
            evidence_tab=str(payload["evidence_tab"] or "summary"),
            navigator_enabled=bool(payload["navigator_enabled"]),
            navigator_width=int(payload["navigator_width"]),
            navigator_height=int(payload["navigator_height"]),
        )

    def save_canvas_workspace_state(self, state: SelectorCanvasWorkspaceState) -> None:
        self.reload()
        values = {
            "schema_version": CANVAS_WORKSPACE_SCHEMA_VERSION,
            "canonical_source_ref": str(state.canonical_source_ref or ""),
            "layout": state.layout,
            "splitter_sizes": list(state.splitter_sizes),
            "splitter_sizes_by_path": {
                str(path): list(sizes)
                for path, sizes in dict(
                    state.splitter_sizes_by_path or {}
                ).items()
            },
            "linked": dict(state.linked or {}),
            "active_pane_id": state.active_pane_id,
            "pane_order": list(state.pane_order),
            "labels": dict(state.labels or {}),
            "presentation_descriptors": [dict(item) for item in state.presentation_descriptors],
            "assignments": dict(state.assignments or {}),
            "display_modes": dict(state.display_modes or {}),
            "crop_source_mode": str(state.crop_source_mode or "active_pane"),
            "crop_source_modes": dict(state.crop_source_modes or {}),
            "evidence_tab": state.evidence_tab,
            "navigator_enabled": bool(state.navigator_enabled),
            "navigator_width": int(state.navigator_width),
            "navigator_height": int(state.navigator_height),
        }
        values = migrate_canvas_workspace_payload(values).payload
        for suffix, value in values.items():
            self._set_validated(f"{CANVAS_WORKSPACE_PREFIX}.{suffix}", value)
        self._save_current()

    def _decode_bytes(
        self,
        *,
        key: str,
        payload: str | None,
        field_name: str,
    ) -> bytes | None:
        if payload in (None, ""):
            return None
        try:
            return base64.b64decode(str(payload).encode("ascii"), validate=True)
        except Exception as exc:
            report_settings_default_fallback(
                key=f"selector.layout.{field_name}_decode_failed",
                message=(
                    translate(
                        "SelectorMessages",
                        "Сохраненное локальное состояние селектора повреждено. "
                        "Поврежденная часть состояния будет сброшена.",
                    )
                ),
                details=f"{key}: {exc}",
            )
            self.reload()
            self._remove_key(key)
            self._save_current()
            return None

    def _set_or_remove(self, key: str, value) -> None:
        if value in (None, ""):
            self._remove_key(key)
            return
        set_nested(self._settings._data, key, value)

    def _set_validated(self, key: str, value) -> None:
        spec = self.registry.get(key)
        if spec is None:
            raise KeyError(f"Unknown selector local-state key: {key}")
        if value in (None, ""):
            self._remove_key(key)
            return
        set_nested(self._settings._data, key, spec.validate(value))

    def _remove_key(self, dotted_key: str) -> None:
        parts = dotted_key.split(".")
        current = self._settings._data
        parents: list[tuple[dict, str]] = []
        for part in parts[:-1]:
            next_value = current.get(part)
            if not isinstance(next_value, dict):
                return
            parents.append((current, part))
            current = next_value
        current.pop(parts[-1], None)
        for parent, part in reversed(parents):
            child = parent.get(part)
            if isinstance(child, dict) and not child:
                parent.pop(part, None)

    def _save_current(self) -> None:
        self._safe_save_raw(self._settings._data)

    def _safe_save_raw(self, payload: dict) -> None:
        if self._unreadable:
            logger.warning("Selector local state was not saved: its file cannot be read path=%s", self.store_path)
            return
        try:
            self.store.save(payload)
        except Exception:
            logger.exception(
                "Failed to save selector local state path=%s",
                self.store_path,
            )


def _encode_bytes(value: bytes | None) -> str | None:
    if value in (None, b""):
        return None
    try:
        raw = bytes(value)
    except Exception:
        raw = value
    return base64.b64encode(raw).decode("ascii")


def _optional_int(value) -> int | None:
    if value is None:
        return None
    return int(value)


def _optional_str(value) -> str | None:
    text = str(value or "").strip()
    return text or None


def _string_tuple(value) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = str(item or "").strip()
        if text and text not in seen:
            result.append(text)
            seen.add(text)
    return tuple(result)


def _string_list(value) -> list[str]:
    return list(_string_tuple(value))


def _int_tuple(value) -> tuple[int, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    result: list[int] = []
    for item in value:
        number = int(item)
        if number >= 0:
            result.append(number)
    return tuple(result)


def _int_list(value) -> list[int]:
    return list(_int_tuple(value))
