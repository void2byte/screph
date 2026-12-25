"""Plugin-owned output targets; this contract neither installs nor runs a platform."""
from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

_ID = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")


@dataclass(frozen=True)
class PlatformSpec:
    id: str
    title: str
    summary: str
    project_consumer: str = "screph_cv"
    artifact_kind: str = "integration_brief"
    guidance: str = ""
    requirements: tuple[str, ...] = ()
    docs_url: str = ""
    translation_context: str = "ModePlatforms"

    def __post_init__(self):
        if not isinstance(self.id, str) or not _ID.fullmatch(self.id):
            raise ValueError("platform_id_invalid")
        for name in ("title", "summary", "project_consumer", "artifact_kind", "guidance", "docs_url", "translation_context"):
            if not isinstance(getattr(self, name), str):
                raise ValueError("platform_field_invalid:" + name)
        if not self.title or self.project_consumer not in {"internal", "screph_cv", "screph_automate", "pyautogui", "ros2"}:
            raise ValueError("platform_output_contract_invalid")
        if not isinstance(self.requirements, tuple) or not all(isinstance(item, str) for item in self.requirements):
            raise ValueError("platform_requirements_invalid")
        if self.docs_url:
            parsed = urlsplit(self.docs_url)
            if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
                raise ValueError("platform_documentation_url_invalid")


def normalize_selection(value) -> dict:
    if not isinstance(value, dict) or set(value) - {"platform_id", "custom_name", "custom_instructions"}:
        raise ValueError("platform_selection_invalid")
    result = {"platform_id": value.get("platform_id", ""),
              "custom_name": value.get("custom_name", ""),
              "custom_instructions": value.get("custom_instructions", "")}
    if not all(isinstance(item, str) for item in result.values()):
        raise ValueError("platform_selection_text_required")
    if not _ID.fullmatch(result["platform_id"]):
        raise ValueError("platform_selection_id_invalid")
    if len(result["custom_name"]) > 120 or len(result["custom_instructions"]) > 8000:
        raise ValueError("platform_selection_too_long")
    if result["platform_id"] == "custom" and not result["custom_name"].strip():
        raise ValueError("platform_custom_name_required")
    return result


def _owner(mode, context, registry):
    selected = registry.resolve(mode, context)
    return selected if selected.platforms else registry.mode(mode)


def platform_choices(mode, context="default", *, registry=None) -> tuple[PlatformSpec, ...]:
    if registry is None:
        from .catalog import get_registry
        registry = get_registry()
    return _owner(mode, context, registry).platforms


def resolve_platform(mode, context="default", selection=None, *, registry=None) -> PlatformSpec:
    if registry is None:
        from .catalog import get_registry
        registry = get_registry()
    from .catalog import PluginUnavailable
    owner = _owner(mode, context, registry)
    if selection is None:
        selection = {"platform_id": owner.default_platform}
    selected = normalize_selection(selection)
    if selected["platform_id"] == "custom":
        return PlatformSpec(
            id="custom", title=selected["custom_name"].strip(),
            summary="Подготовка интеграции по требованиям пользователя.",
            project_consumer="internal",
            guidance=selected["custom_instructions"],
            requirements=("Формат и интерфейс целевой среды", "Проверка адаптера в целевой среде"),
        )
    for spec in owner.platforms:
        if spec.id == selected["platform_id"]:
            return spec
    raise PluginUnavailable("mode_platform_unavailable:" + selected["platform_id"])


def validate_platform_catalog(spec):
    if not isinstance(spec.platforms, tuple) or not all(isinstance(item, PlatformSpec) for item in spec.platforms):
        raise ValueError("mode_platform_catalog_invalid")
    ids = [item.id for item in spec.platforms]
    if len(set(ids)) != len(ids) or "custom" in ids:
        raise ValueError("mode_platform_duplicate_or_reserved_id")
    if bool(ids) != bool(spec.default_platform) or (ids and spec.default_platform not in ids):
        raise ValueError("mode_platform_default_invalid")
