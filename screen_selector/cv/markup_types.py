from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .app_mode import AppMode, parse_app_mode


@dataclass(frozen=True)
class MarkupTypeDefinition:
    type_id: str
    label: str
    description: str = ""
    legacy_element_type: str = ""

    def __post_init__(self) -> None:
        type_id = str(self.type_id or "").strip().upper()
        if not type_id:
            raise ValueError("Markup type_id is required.")
        object.__setattr__(self, "type_id", type_id)
        object.__setattr__(self, "label", str(self.label or type_id).strip())
        object.__setattr__(self, "description", str(self.description or ""))
        object.__setattr__(
            self,
            "legacy_element_type",
            str(self.legacy_element_type or "").strip().lower(),
        )

    def to_dict(self) -> dict[str, str]:
        payload = {
            "type_id": self.type_id,
            "label": self.label,
        }
        if self.description:
            payload["description"] = self.description
        if self.legacy_element_type:
            payload["legacy_element_type"] = self.legacy_element_type
        return payload


@dataclass(frozen=True)
class MarkupTypeRef:
    type_namespace: str
    type_catalog_id: str
    type_id: str
    legacy_element_type: str = "generic"

    def to_dict(self) -> dict[str, str]:
        return {
            "type_namespace": self.type_namespace,
            "type_catalog_id": self.type_catalog_id,
            "type_id": self.type_id,
        }


@dataclass(frozen=True)
class MarkupTypeCatalog:
    catalog_id: str
    type_namespace: str
    label: str
    cv_mode: str
    types: tuple[MarkupTypeDefinition, ...]

    def __post_init__(self) -> None:
        catalog_id = str(self.catalog_id or "").strip()
        namespace = str(self.type_namespace or "").strip()
        if not catalog_id:
            raise ValueError("Markup type catalog_id is required.")
        if not namespace:
            raise ValueError("Markup type namespace is required.")
        if not self.types:
            raise ValueError(f"Markup type catalog {catalog_id!r} must define types.")
        seen: set[str] = set()
        for item in self.types:
            if item.type_id in seen:
                raise ValueError(
                    f"Markup type catalog {catalog_id!r} has duplicate type_id "
                    f"{item.type_id!r}."
                )
            seen.add(item.type_id)
        object.__setattr__(self, "catalog_id", catalog_id)
        object.__setattr__(self, "type_namespace", namespace)
        object.__setattr__(self, "label", str(self.label or catalog_id).strip())
        object.__setattr__(self, "cv_mode", str(self.cv_mode or "").strip())

    @property
    def type_ids(self) -> tuple[str, ...]:
        return tuple(item.type_id for item in self.types)

    def require_type(self, type_id: object) -> MarkupTypeDefinition:
        normalized = str(type_id or "").strip().upper()
        for item in self.types:
            if item.type_id == normalized:
                return item
        allowed = ", ".join(self.type_ids)
        raise ValueError(
            f"Unknown markup type {type_id!r} for catalog {self.catalog_id!r}; "
            f"expected one of: {allowed}."
        )

    def resolve_type(self, type_value: object) -> MarkupTypeDefinition:
        raw = str(type_value or "").strip()
        if not raw:
            allowed = ", ".join(self.type_ids)
            raise ValueError(
                f"Markup type value is required for catalog {self.catalog_id!r}; "
                f"expected one of: {allowed}."
            )
        normalized_type_id = raw.upper()
        for item in self.types:
            if item.type_id == normalized_type_id:
                return item
        normalized_legacy = raw.lower()
        for item in self.types:
            if item.legacy_element_type == normalized_legacy:
                return item
        allowed = ", ".join(self.type_ids)
        raise ValueError(
            f"Unknown markup type {type_value!r} for catalog {self.catalog_id!r}; "
            f"expected one of: {allowed}."
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "catalog_id": self.catalog_id,
            "type_namespace": self.type_namespace,
            "label": self.label,
            "cv_mode": self.cv_mode,
            "types": [item.to_dict() for item in self.types],
        }


def _type(
    type_id: str,
    label: str = "",
    *,
    description: str = "",
    legacy_element_type: str = "",
) -> MarkupTypeDefinition:
    return MarkupTypeDefinition(
        type_id=type_id,
        label=label or type_id.replace("_", " ").title(),
        description=description,
        legacy_element_type=legacy_element_type,
    )


GUI_AUTOMATION_MARKUP_CATALOG = MarkupTypeCatalog(
    catalog_id="gui_automation",
    type_namespace="screph.gui_automation",
    label="GUI automation",
    cv_mode=AppMode.GUI_AUTOMATION.value,
    # Only kinds that change behaviour. What an element is for (button, field,
    # icon, menu item ...) is written in its description.
    types=(
        _type("REGION"),
        _type("SELECTION_AREA", legacy_element_type="selection_area"),
        _type("IMAGE", legacy_element_type="image"),
        _type("CONTAINER", legacy_element_type="container"),
    ),
)

# Removed GUI control kinds: they only labelled elements. Projects
# saved earlier still carry them; loading turns such an element into a plain region.
REMOVED_GUI_TYPE_IDS = frozenset({
    "BUTTON", "TEXT_INPUT", "LABEL", "CHECKBOX", "SLIDER", "DROPDOWN", "LIST_ITEM",
    "ICON", "MENU_ITEM", "DIALOG", "TOOLBAR", "SCROLL_AREA", "TABLE_CELL",
})
REMOVED_GUI_ELEMENT_TYPES = frozenset({
    "button", "text_input", "label", "checkbox", "slider", "dropdown", "list_item", "icon",
})


def migrate_removed_gui_markup_type(
    element_type: object, type_catalog_id: object, type_id: object,
) -> tuple[str, str, str]:
    """One-way load migration of a removed GUI label kind to a plain region.

    Returns ``(element_type, type_catalog_id, type_id)``; other values pass unchanged.
    """
    element_value = str(element_type or "generic").strip().lower() or "generic"
    catalog_value = str(type_catalog_id or "")
    type_value = str(type_id or "")
    if element_value in REMOVED_GUI_ELEMENT_TYPES:
        element_value = "generic"
    if (catalog_value == "gui_automation"
            and type_value.strip().upper() in REMOVED_GUI_TYPE_IDS):
        type_value = "REGION"
    return element_value, catalog_value, type_value

GENERAL_IMAGE_MARKUP_CATALOG = MarkupTypeCatalog(
    catalog_id="general_image",
    type_namespace="screph.general_image",
    label="General image",
    cv_mode=AppMode.GENERAL.value,
    types=(
        _type("OBJECT"),
        _type("OBJECT_PART"),
        _type("REGION"),
        _type("TEXT"),
        _type("SYMBOL"),
        _type("PATTERN"),
        _type("BACKGROUND"),
        _type("MASK"),
        _type("MEASUREMENT_AREA"),
        _type("UNKNOWN_CANDIDATE"),
    ),
)

UAV_MARKUP_CATALOG = MarkupTypeCatalog(
    catalog_id="uav",
    type_namespace="screph.uav",
    label="UAV",
    cv_mode=AppMode.UAV.value,
    types=(
        _type("AERIAL_FRAME"),
        _type("AOI"),
        _type("TILE"),
        _type("OBJECT_CANDIDATE"),
        _type("VEHICLE"),
        _type("PERSON"),
        _type("BUILDING"),
        _type("ROAD"),
        _type("WATER"),
        _type("VEGETATION"),
        _type("CHANGE_REGION"),
        _type("TRACK_GROUP"),
        _type("GEO_OBSERVATION"),
        _type("QUALITY_ISSUE"),
    ),
)

INDUSTRIAL_MARKUP_CATALOG = MarkupTypeCatalog(
    catalog_id="industrial",
    type_namespace="screph.industrial",
    label="Industrial",
    cv_mode=AppMode.INDUSTRIAL.value,
    types=(
        _type("PART"),
        _type("DEFECT"),
        _type("EDGE"),
        _type("HOLE"),
        _type("SURFACE"),
        _type("FASTENER"),
        _type("MEASUREMENT_ZONE"),
        _type("TOLERANCE_REGION"),
        _type("REFERENCE_MARK"),
        _type("TOOLPATH_ZONE"),
    ),
)

GROUND_ROBOTICS_MARKUP_CATALOG = MarkupTypeCatalog(
    catalog_id="ground_robotics",
    type_namespace="screph.ground_robotics",
    label="Ground robotics",
    cv_mode=AppMode.GROUND_ROBOTICS.value,
    types=(
        _type("OBSTACLE"),
        _type("TRAVERSABLE_AREA"),
        _type("NON_TRAVERSABLE_AREA"),
        _type("HAZARD"),
        _type("LANDMARK"),
        _type("PATH_CORRIDOR"),
        _type("DEPTH_REGION"),
        _type("SENSOR_ARTIFACT"),
        _type("MAP_REGION"),
    ),
)

_CATALOGS_BY_ID = {
    catalog.catalog_id: catalog
    for catalog in (
        GUI_AUTOMATION_MARKUP_CATALOG,
        GENERAL_IMAGE_MARKUP_CATALOG,
        UAV_MARKUP_CATALOG,
        INDUSTRIAL_MARKUP_CATALOG,
        GROUND_ROBOTICS_MARKUP_CATALOG,
    )
}

_MODE_TO_CATALOG_ID = {
    AppMode.GENERAL.value: GENERAL_IMAGE_MARKUP_CATALOG.catalog_id,
    AppMode.GUI_AUTOMATION.value: GUI_AUTOMATION_MARKUP_CATALOG.catalog_id,
    AppMode.UAV.value: UAV_MARKUP_CATALOG.catalog_id,
    AppMode.INDUSTRIAL.value: INDUSTRIAL_MARKUP_CATALOG.catalog_id,
    AppMode.GROUND_ROBOTICS.value: GROUND_ROBOTICS_MARKUP_CATALOG.catalog_id,
    "general_image": GENERAL_IMAGE_MARKUP_CATALOG.catalog_id,
}

_QUICK_CREATE_TYPE_BY_CATALOG_AND_PURPOSE = {
    ("gui_automation", "selection_area"): "SELECTION_AREA",
    ("general_image", "selection_area"): "REGION",
    ("uav", "selection_area"): "AOI",
    ("industrial", "selection_area"): "MEASUREMENT_ZONE",
    ("ground_robotics", "selection_area"): "MAP_REGION",
}


def all_markup_type_catalogs() -> tuple[MarkupTypeCatalog, ...]:
    return tuple(_CATALOGS_BY_ID.values())


def require_markup_type_catalog(catalog_id: object) -> MarkupTypeCatalog:
    normalized = str(catalog_id or "").strip()
    catalog = _CATALOGS_BY_ID.get(normalized)
    if catalog is None:
        allowed = ", ".join(sorted(_CATALOGS_BY_ID))
        raise ValueError(
            f"Unknown markup type catalog {catalog_id!r}; expected one of: {allowed}."
        )
    return catalog


def catalog_for_mode(cv_mode: object) -> MarkupTypeCatalog:
    raw = str(getattr(cv_mode, "value", cv_mode) or "").strip().lower()
    if raw in _MODE_TO_CATALOG_ID:
        return require_markup_type_catalog(_MODE_TO_CATALOG_ID[raw])
    try:
        parsed = parse_app_mode(raw)
    except ValueError as exc:
        allowed = ", ".join(sorted(_MODE_TO_CATALOG_ID))
        raise ValueError(
            f"Unknown markup catalog mode {cv_mode!r}; expected one of: {allowed}."
        ) from exc
    return require_markup_type_catalog(_MODE_TO_CATALOG_ID[parsed.value])


def validate_markup_type_ref(
    *,
    catalog_id: object,
    type_id: object,
) -> dict[str, str]:
    catalog = require_markup_type_catalog(catalog_id)
    definition = catalog.require_type(type_id)
    return {
        "type_namespace": catalog.type_namespace,
        "type_catalog_id": catalog.catalog_id,
        "type_id": definition.type_id,
    }


def resolve_markup_type_ref(
    *,
    catalog_id: object,
    type_value: object,
    default_legacy_element_type: str = "generic",
) -> MarkupTypeRef:
    catalog = require_markup_type_catalog(catalog_id)
    definition = catalog.resolve_type(type_value)
    return MarkupTypeRef(
        type_namespace=catalog.type_namespace,
        type_catalog_id=catalog.catalog_id,
        type_id=definition.type_id,
        legacy_element_type=definition.legacy_element_type
        or str(default_legacy_element_type or "generic").strip().lower()
        or "generic",
    )


def quick_create_markup_type_ref(
    *,
    catalog_id: object,
    purpose: object,
) -> MarkupTypeRef:
    catalog = require_markup_type_catalog(catalog_id)
    purpose_key = str(purpose or "").strip().lower()
    type_id = _QUICK_CREATE_TYPE_BY_CATALOG_AND_PURPOSE.get(
        (catalog.catalog_id, purpose_key)
    )
    if not type_id:
        raise ValueError(
            "No quick-create markup type is configured for "
            f"catalog {catalog.catalog_id!r} and purpose {purpose_key!r}."
        )
    definition = catalog.require_type(type_id)
    return MarkupTypeRef(
        type_namespace=catalog.type_namespace,
        type_catalog_id=catalog.catalog_id,
        type_id=definition.type_id,
        legacy_element_type=definition.legacy_element_type or purpose_key or "generic",
    )


def markup_type_state_values(
    catalog: MarkupTypeCatalog | dict[str, Any] | None,
) -> tuple[str, ...]:
    if isinstance(catalog, MarkupTypeCatalog):
        return catalog.type_ids
    if not isinstance(catalog, dict):
        return ()
    raw_types = catalog.get("types")
    if not isinstance(raw_types, (list, tuple)):
        return ()
    values: list[str] = []
    seen: set[str] = set()
    for item in raw_types:
        if not isinstance(item, dict):
            continue
        type_id = str(item.get("type_id") or "").strip().upper()
        if type_id and type_id not in seen:
            seen.add(type_id)
            values.append(type_id)
    return tuple(values)


def active_markup_type_catalog_for_owner(
    owner: object,
    *,
    default_catalog_id: str = "gui_automation",
) -> MarkupTypeCatalog:
    explicit = _first_text_attr(
        owner,
        (
            "active_markup_catalog_id",
            "markup_type_catalog_id",
            "type_catalog_id",
        ),
    )
    if explicit:
        return require_markup_type_catalog(explicit)

    main_window = getattr(owner, "main_window", None) or getattr(owner, "mw", None)
    explicit = _first_text_attr(
        main_window,
        (
            "active_markup_catalog_id",
            "markup_type_catalog_id",
            "type_catalog_id",
        ),
    )
    if explicit:
        return require_markup_type_catalog(explicit)

    cv_panel = None
    if main_window is not None:
        cv_panel = getattr(main_window, "cv_panel_widget", None) or getattr(
            main_window,
            "cv_panel",
            None,
        )
    if cv_panel is None:
        cv_panel = getattr(owner, "cv_panel_widget", None) or getattr(owner, "cv_panel", None)
    if cv_panel is None and (
        hasattr(owner, "settings_manager")
        or hasattr(owner, "mw")
        or hasattr(owner, "main_window")
    ):
        cv_panel = owner
    if cv_panel is not None:
        from screen_selector.cv.settings_access import cv_app_mode_for_panel

        return catalog_for_mode(
            cv_app_mode_for_panel(cv_panel, context="ActiveMarkupTypeCatalog")
        )

    return require_markup_type_catalog(default_catalog_id)


def _first_text_attr(owner: object, names: tuple[str, ...]) -> str:
    if owner is None:
        return ""
    if isinstance(owner, dict):
        for name in names:
            value = str(owner.get(name) or "").strip()
            if value:
                return value
        return ""
    for name in names:
        value = str(getattr(owner, name, "") or "").strip()
        if value:
            return value
    return ""
