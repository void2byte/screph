from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Iterable

from packaging.version import InvalidVersion, Version

from project_core.paths import project_artifact_dir_name
from optional_features.codegen import (
    CODEGEN_MODE,
)
from screen_selector.selector.persistence.save_strategies import (
    BasicSaveStrategy,
    InputEmulationSaveStrategy,
    PyAutoGuiSaveStrategy,
    SaveStrategy,
    ScrephCvSaveStrategy,
)
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from screen_selector.program_mode import ProgramMode, parse_program_mode
from screen_selector.project_consumer_policy import (
    PROJECT_CONSUMER_IDS,
    project_consumers_for_mode,
    require_project_consumer,
)
from screph_process.messages import translate

SAVE_TARGET_INTERNAL = "internal"
SAVE_TARGET_SCREPH_CV = "screph_cv"
SAVE_TARGET_SCREPH_AUTOMATE = "screph_automate"
SAVE_TARGET_PYAUTOGUI = "pyautogui"
SAVE_TARGET_ROS2 = "ros2"

SAVE_SCOPE_CURRENT = "current_project"
SAVE_SCOPE_SUBPROJECT = "subproject"
SAVE_SCOPE_ASK = "ask_each_time"
SAVE_PROFILE_SETTINGS_KEY = "save_profile"

DEFAULT_PROJECT_PYTHON_VERSION = "3.12.10"
from screen_selector.selector.persistence.project_dependency_catalog import (
    DEFAULT_VERSIONS as PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FeatureOutputProfile:
    mode: str = "full"
    coordinate_space: str = "screenshot_raw_px"
    include_color_formats: tuple[str, ...] = ("rgb", "hex", "hsv")
    include_assets: bool = True
    include_summary: bool = True
    include_owner_links: bool = True
    include_debug: bool = False


@dataclass(frozen=True)
class AgentDocumentProfile:
    """Experimental post-save projection policy for AI-facing documents."""

    enabled: bool = False
    use_for_agent_handoff: bool = True
    detail_level: str = "balanced"
    archive_referenced_json: bool = True
    include_geometry: bool = True
    include_relations: bool = True
    include_visual_resource_catalog: bool = True
    include_cv_summaries: bool = True
    include_capture_context: bool = False
    include_ui_state: bool = False
    include_diagnostics: bool = False
    include_empty_sections: bool = False
    pretty_print: bool = False
    max_entities_per_section: int = 500
    max_text_chars: int = 4000


@dataclass(frozen=True)
class ProjectPythonEnvironmentProfile:
    """Post-save Python workspace preparation policy."""

    enabled: bool = True
    manager: str = "auto"
    python_version: str = DEFAULT_PROJECT_PYTHON_VERSION
    missing_component_action: str = "ask"
    dependency_versions: dict[str, str] = field(
        default_factory=lambda: dict(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS)
    )
    create_pyproject: bool = True
    create_requirements: bool = True
    sync_dependencies: bool = True
    allow_network: bool = True
    include_target_dependencies: bool = True
    include_ml_dependencies: bool = False
    setup_timeout_seconds: int = 900


@dataclass(frozen=True)
class ResultProjectProfile:
    """Settings applied when preparing the result project workspace."""

    agent_documents: AgentDocumentProfile = field(default_factory=AgentDocumentProfile)
    python_environment: ProjectPythonEnvironmentProfile = field(
        default_factory=ProjectPythonEnvironmentProfile
    )


@dataclass(frozen=True)
class SaveProfile:
    project_target_by_mode: dict[str, str] = field(
        default_factory=lambda: {
            ProgramMode.GENERAL.value: SAVE_TARGET_SCREPH_CV,
            ProgramMode.GUI_AUTOMATION.value: SAVE_TARGET_SCREPH_AUTOMATE,
            ProgramMode.INDUSTRIAL.value: SAVE_TARGET_SCREPH_CV,
            ProgramMode.UAV.value: SAVE_TARGET_SCREPH_CV,
            ProgramMode.GROUND_ROBOTICS.value: SAVE_TARGET_SCREPH_CV,
        }
    )
    code_tool_mode: str = "codegen"
    open_code_tool_after_save: bool = False
    auto_start_code_agent: bool = True
    save_scope: str = SAVE_SCOPE_CURRENT
    feature_output_profile: FeatureOutputProfile = field(
        default_factory=FeatureOutputProfile
    )
    result_project: ResultProjectProfile = field(default_factory=ResultProjectProfile)


@dataclass(frozen=True)
class SaveTargetDescriptor:
    id: str
    label: str
    short_label: str
    primary_filename: str
    open_result_kind: str


DEFAULT_SAVE_PROFILE = SaveProfile()

_SETTINGS_OWNER = "screen_selector"
_SETTINGS_STORE = "SettingsManager"
_SETTINGS_PATH = "<SettingsManager:settings_modules/settings.json>"
_IN_MEMORY_SETTINGS_PATH = "<in-memory:screen_selector.save_profile>"
_REPORTED_SETTINGS_ISSUES: set[tuple[str, str, str]] = set()

_SAVE_TARGETS: tuple[SaveTargetDescriptor, ...] = (
    SaveTargetDescriptor(
        id=SAVE_TARGET_INTERNAL,
        label="Общий проект",
        short_label="Project",
        primary_filename="project.json",
        open_result_kind="folder",
    ),
    SaveTargetDescriptor(
        id=SAVE_TARGET_SCREPH_AUTOMATE,
        label="Screph Automate",
        short_label="Auto",
        primary_filename="main.py",
        open_result_kind="automation_manager",
    ),
    SaveTargetDescriptor(
        id=SAVE_TARGET_PYAUTOGUI,
        label="PyAutoGUI",
        short_label="PyAG",
        primary_filename="main.py",
        open_result_kind="main_py",
    ),
)

_SCREPH_CV_TARGET = SaveTargetDescriptor(
    id=SAVE_TARGET_SCREPH_CV,
    label="Screph CV (OpenCV / NumPy)",
    short_label="CV",
    primary_filename="project.json",
    open_result_kind="cv_workspace",
)

_ROS2_TARGET = SaveTargetDescriptor(
    id=SAVE_TARGET_ROS2,
    label="Узел ROS 2",
    short_label="ROS 2",
    primary_filename="ROS_PACKAGE.md",
    open_result_kind="ros_workspace",
)

_SAVE_SCOPE_IDS = {SAVE_SCOPE_CURRENT, SAVE_SCOPE_SUBPROJECT, SAVE_SCOPE_ASK}
_FEATURE_OUTPUT_MODES = {"compact", "full", "automation", "llm", "debug"}
_FEATURE_COORDINATE_SPACE_ALIASES = {
    "screenshot": "screenshot_raw_px",
    "screenshot_raw_px": "screenshot_raw_px",
    "canvas": "canvas_logical_px",
    "canvas_logical_px": "canvas_logical_px",
    "screen": "screen_physical_px",
    "screen_physical_px": "screen_physical_px",
    "screen_logical_px": "screen_logical_px",
    "window": "window_logical_px",
    "window_logical_px": "window_logical_px",
    "window_client_logical_px": "window_client_logical_px",
}
_FEATURE_COORDINATE_SPACES = set(_FEATURE_COORDINATE_SPACE_ALIASES.values())
_FEATURE_COLOR_FORMATS = ("rgb", "hex", "hsv")
_AGENT_DOCUMENT_DETAIL_LEVELS = {"compact", "balanced", "audit"}
_PROJECT_PYTHON_ENVIRONMENT_MANAGERS = {"auto", "uv", "venv"}
_PROJECT_PYTHON_ENVIRONMENT_MISSING_ACTIONS = {"ask", "install", "fail"}
_EDITOR_BASE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Trae", "trae"),
    ("PearAI", "pearai"),
    ("Codex VS Code", "codex_vscode"),
    ("Codex for Windows", "codex_cli"),
)
_CODE_TOOL_MODES = frozenset(
    {"none", CODEGEN_MODE, *(mode for _label, mode in _EDITOR_BASE_OPTIONS)}
)


def _effective_default_save_profile() -> SaveProfile:
    return SaveProfile(code_tool_mode=CODEGEN_MODE)


def get_default_save_profile() -> SaveProfile:
    return _effective_default_save_profile()


def save_profile_to_dict(profile: SaveProfile | dict | None) -> dict[str, object]:
    normalized = normalize_save_profile(profile)
    return asdict(normalized)


def save_profile_to_settings_dict(
    profile: SaveProfile | dict | None,
) -> dict[str, object]:
    normalized = normalize_save_profile(profile)
    payload = asdict(normalized)
    payload["project_target_by_mode"] = dict(normalized.project_target_by_mode)
    feature_payload = dict(payload.get("feature_output_profile") or {})
    feature_payload["include_color_formats"] = list(
        normalized.feature_output_profile.include_color_formats
    )
    payload["feature_output_profile"] = feature_payload
    return payload


def _report_settings_issue_once(
    *,
    key: str,
    message: str,
    reason: str,
    context: str,
    details: str = "",
    fallback_value: Any = None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    path: str = _SETTINGS_PATH,
) -> None:
    issue_id = (context, key, reason)
    if issue_id in _REPORTED_SETTINGS_ISSUES:
        return
    _REPORTED_SETTINGS_ISSUES.add(issue_id)
    report_settings_issue(
        SettingsIssue(
            key=key,
            owner=_SETTINGS_OWNER,
            store=_SETTINGS_STORE,
            path=path,
            reason=reason,
            message=message,
            details=details,
            fallback_value=fallback_value,
            severity=severity,
            user_action=(
                translate(
                    "SelectorMessages",
                    "Откройте окно настроек сохранения и примените профиль заново или "
                    "выполните явный сброс settings.",
                )
            ),
        )
    )


def load_user_save_profile(
    settings_manager: Any,
    *,
    context: str = "SelectorSaveProfile",
    report_missing_backend: bool = False,
) -> SaveProfile:
    default_profile = get_default_save_profile()
    default_payload = save_profile_to_settings_dict(default_profile)
    if settings_manager is None:
        if report_missing_backend:
            _report_settings_issue_once(
                key="save_profile.settings_backend_missing",
                message=(
                    translate(
                        "SelectorMessages",
                        "Selector запущен без backend настроек. Профиль сохранения будет "
                        "взят из значений по умолчанию.",
                    )
                ),
                reason="settings_backend_missing",
                context=context,
                details=translate(
                    "SelectorMessages",
                    "{context} не получил injected settings_manager.",
                ).format(context=context),
                fallback_value=default_payload,
                severity=SettingsIssueSeverity.WARNING,
                path=_IN_MEMORY_SETTINGS_PATH,
            )
        return default_profile
    try:
        payload = settings_manager.get_setting(
            SAVE_PROFILE_SETTINGS_KEY,
            default_payload,
            expected_type=dict,
        )
    except TypeError:
        try:
            payload = settings_manager.get_setting(
                SAVE_PROFILE_SETTINGS_KEY,
                default_payload,
            )
        except Exception as exc:
            return _fallback_save_profile_after_read_error(
                context=context,
                default_profile=default_profile,
                default_payload=default_payload,
                exc=exc,
            )
    except Exception as exc:
        return _fallback_save_profile_after_read_error(
            context=context,
            default_profile=default_profile,
            default_payload=default_payload,
            exc=exc,
        )

    if not isinstance(payload, dict):
        _report_settings_issue_once(
            key=SAVE_PROFILE_SETTINGS_KEY,
            message=(
                translate(
                    "SelectorMessages",
                    "Настройка профиля сохранения имеет некорректный тип. Используется "
                    "профиль по умолчанию.",
                )
            ),
            reason="default_fallback",
            context=context,
            details=translate(
                "SelectorMessages",
                "Получено: {name}; ожидался dict.",
            ).format(name=type(payload).__name__),
            fallback_value=default_payload,
        )
        return default_profile
    try:
        return normalize_save_profile(payload)
    except (TypeError, ValueError) as exc:
        logger.error("Obsolete or invalid save profile setting: %s", exc)
        _report_settings_issue_once(
            key=SAVE_PROFILE_SETTINGS_KEY,
            message=(
                translate(
                    "SelectorMessages",
                    "Профиль сохранения использует устаревший или некорректный формат и "
                    "был явно сброшен.",
                )
            ),
            reason="schema_reset",
            context=context,
            details=translate("SelectorMessages", "Ошибка контракта: {exc}").format(exc=exc),
            fallback_value=default_payload,
        )
        return default_profile


def _fallback_save_profile_after_read_error(
    *,
    context: str,
    default_profile: SaveProfile,
    default_payload: dict[str, object],
    exc: Exception,
) -> SaveProfile:
    logger.exception("Failed to load selector save profile setting")
    _report_settings_issue_once(
        key=SAVE_PROFILE_SETTINGS_KEY,
        message=(
            translate(
                "SelectorMessages",
                "Не удалось загрузить настройку профиля сохранения. Используется профиль "
                "по умолчанию.",
            )
        ),
        reason="default_fallback",
        context=context,
        details=translate("SelectorMessages", "Ошибка: {exc}").format(exc=exc),
        fallback_value=default_payload,
    )
    return default_profile


def save_user_save_profile(
    settings_manager: Any,
    profile: SaveProfile | dict | None,
    *,
    context: str = "SelectorSaveProfile",
) -> bool:
    payload = save_profile_to_settings_dict(profile)
    if settings_manager is None:
        _report_settings_issue_once(
            key="save_profile.settings_backend_missing",
            message=(
                translate(
                    "SelectorMessages",
                    "Selector не получил backend настроек. Профиль сохранения применен "
                    "только к текущей сессии.",
                )
            ),
            reason="save_failed",
            context=context,
            details=translate(
                "SelectorMessages",
                "{context} не получил injected settings_manager.",
            ).format(context=context),
            fallback_value=payload,
            severity=SettingsIssueSeverity.WARNING,
            path=_IN_MEMORY_SETTINGS_PATH,
        )
        return False
    try:
        result = settings_manager.set_setting(SAVE_PROFILE_SETTINGS_KEY, payload)
    except Exception as exc:
        logger.exception("Failed to save selector save profile setting")
        _report_settings_issue_once(
            key=SAVE_PROFILE_SETTINGS_KEY,
            message=(
                translate(
                    "SelectorMessages",
                    "Не удалось сохранить профиль сохранения. После рестарта он может быть "
                    "сброшен.",
                )
            ),
            reason="save_failed",
            context=context,
            details=translate("SelectorMessages", "Ошибка: {exc}").format(exc=exc),
            fallback_value=payload,
        )
        return False
    if result is False:
        _report_settings_issue_once(
            key=SAVE_PROFILE_SETTINGS_KEY,
            message=(
                translate(
                    "SelectorMessages",
                    "Backend настроек отказался сохранить профиль сохранения. После "
                    "рестарта он может быть сброшен.",
                )
            ),
            reason="save_failed",
            context=context,
            fallback_value=payload,
        )
        return False

    flush = getattr(settings_manager, "flush_pending_save", None)
    if callable(flush):
        try:
            flush()
        except Exception as exc:
            logger.exception("Failed to flush selector save profile setting")
            _report_settings_issue_once(
                key=SAVE_PROFILE_SETTINGS_KEY,
                message=(
                    translate(
                        "SelectorMessages",
                        "Профиль сохранения был применен, но не удалось дождаться записи "
                        "settings на диск.",
                    )
                ),
                reason="flush_failed",
                context=context,
                details=translate("SelectorMessages", "Ошибка: {exc}").format(exc=exc),
                fallback_value=payload,
            )
            return False
    return True


def _normalize_feature_color_formats(raw: object) -> tuple[str, ...]:
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, Iterable):
        items = list(raw)
    else:
        items = []
    normalized: list[str] = []
    seen: set[str] = set()
    for candidate in _FEATURE_COLOR_FORMATS:
        if candidate in seen:
            continue
        if any(str(item or "").strip().lower() == candidate for item in items):
            normalized.append(candidate)
            seen.add(candidate)
    return tuple(normalized or list(_FEATURE_COLOR_FORMATS))


def normalize_feature_output_profile(
    raw: FeatureOutputProfile | dict | None,
) -> FeatureOutputProfile:
    if isinstance(raw, FeatureOutputProfile):
        candidate = raw
    else:
        payload = dict(raw or {})
        candidate = FeatureOutputProfile(
            mode=str(payload.get("mode") or "full").strip() or "full",
            coordinate_space=str(
                payload.get("coordinate_space") or "screenshot_raw_px"
            ).strip()
            or "screenshot_raw_px",
            include_color_formats=_normalize_feature_color_formats(
                payload.get(
                    "include_color_formats", payload.get("include_color_spaces")
                )
            ),
            include_assets=bool(payload.get("include_assets", True)),
            include_summary=bool(payload.get("include_summary", True)),
            include_owner_links=bool(payload.get("include_owner_links", True)),
            include_debug=bool(payload.get("include_debug", False)),
        )
    mode = candidate.mode if candidate.mode in _FEATURE_OUTPUT_MODES else "full"
    space = _FEATURE_COORDINATE_SPACE_ALIASES.get(
        str(candidate.coordinate_space or "").strip().lower(),
        "screenshot_raw_px",
    )
    return FeatureOutputProfile(
        mode=mode,
        coordinate_space=space,
        include_color_formats=_normalize_feature_color_formats(
            candidate.include_color_formats
        ),
        include_assets=bool(candidate.include_assets),
        include_summary=bool(candidate.include_summary),
        include_owner_links=bool(candidate.include_owner_links),
        include_debug=bool(candidate.include_debug),
    )


def normalize_agent_document_profile(
    raw: AgentDocumentProfile | dict | None,
) -> AgentDocumentProfile:
    if isinstance(raw, AgentDocumentProfile):
        candidate = raw
    else:
        payload = dict(raw or {})
        candidate = AgentDocumentProfile(
            enabled=_agent_document_boolean(
                payload.get("enabled", False), name="enabled"
            ),
            use_for_agent_handoff=_agent_document_boolean(
                payload.get("use_for_agent_handoff", True),
                name="use_for_agent_handoff",
            ),
            detail_level=_agent_document_detail_level(
                payload.get("detail_level", "balanced")
            ),
            archive_referenced_json=_agent_document_boolean(
                payload.get("archive_referenced_json", True),
                name="archive_referenced_json",
            ),
            include_geometry=_agent_document_boolean(
                payload.get("include_geometry", True), name="include_geometry"
            ),
            include_relations=_agent_document_boolean(
                payload.get("include_relations", True), name="include_relations"
            ),
            include_visual_resource_catalog=_agent_document_boolean(
                payload.get("include_visual_resource_catalog", True),
                name="include_visual_resource_catalog",
            ),
            include_cv_summaries=_agent_document_boolean(
                payload.get("include_cv_summaries", True),
                name="include_cv_summaries",
            ),
            include_capture_context=_agent_document_boolean(
                payload.get("include_capture_context", False),
                name="include_capture_context",
            ),
            include_ui_state=_agent_document_boolean(
                payload.get("include_ui_state", False), name="include_ui_state"
            ),
            include_diagnostics=_agent_document_boolean(
                payload.get("include_diagnostics", False),
                name="include_diagnostics",
            ),
            include_empty_sections=_agent_document_boolean(
                payload.get("include_empty_sections", False),
                name="include_empty_sections",
            ),
            pretty_print=_agent_document_boolean(
                payload.get("pretty_print", False), name="pretty_print"
            ),
            max_entities_per_section=_agent_document_integer(
                payload.get("max_entities_per_section", 500),
                minimum=1,
                maximum=10_000,
                name="max_entities_per_section",
            ),
            max_text_chars=_agent_document_integer(
                payload.get("max_text_chars", 4000),
                minimum=128,
                maximum=65_536,
                name="max_text_chars",
            ),
        )
    detail_level = _agent_document_detail_level(candidate.detail_level)
    return AgentDocumentProfile(
        enabled=_agent_document_boolean(candidate.enabled, name="enabled"),
        use_for_agent_handoff=_agent_document_boolean(
            candidate.use_for_agent_handoff,
            name="use_for_agent_handoff",
        ),
        detail_level=detail_level,
        archive_referenced_json=_agent_document_boolean(
            candidate.archive_referenced_json,
            name="archive_referenced_json",
        ),
        include_geometry=_agent_document_boolean(
            candidate.include_geometry, name="include_geometry"
        ),
        include_relations=_agent_document_boolean(
            candidate.include_relations, name="include_relations"
        ),
        include_visual_resource_catalog=_agent_document_boolean(
            candidate.include_visual_resource_catalog,
            name="include_visual_resource_catalog",
        ),
        include_cv_summaries=_agent_document_boolean(
            candidate.include_cv_summaries, name="include_cv_summaries"
        ),
        include_capture_context=_agent_document_boolean(
            candidate.include_capture_context,
            name="include_capture_context",
        ),
        include_ui_state=_agent_document_boolean(
            candidate.include_ui_state, name="include_ui_state"
        ),
        include_diagnostics=_agent_document_boolean(
            candidate.include_diagnostics, name="include_diagnostics"
        ),
        include_empty_sections=_agent_document_boolean(
            candidate.include_empty_sections,
            name="include_empty_sections",
        ),
        pretty_print=_agent_document_boolean(
            candidate.pretty_print, name="pretty_print"
        ),
        max_entities_per_section=_agent_document_integer(
            candidate.max_entities_per_section,
            minimum=1,
            maximum=10_000,
            name="max_entities_per_section",
        ),
        max_text_chars=_agent_document_integer(
            candidate.max_text_chars,
            minimum=128,
            maximum=65_536,
            name="max_text_chars",
        ),
    )


def _agent_document_boolean(value: object, *, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(
            f"save_profile.result_project.agent_documents.{name} must be a boolean"
        )
    return value


def _agent_document_detail_level(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(
            "save_profile.result_project.agent_documents.detail_level must be a string"
        )
    normalized = value.strip()
    if normalized not in _AGENT_DOCUMENT_DETAIL_LEVELS:
        raise ValueError(
            "save_profile.result_project.agent_documents.detail_level is invalid"
        )
    return normalized


def _agent_document_integer(
    value: object,
    *,
    minimum: int,
    maximum: int,
    name: str,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"save_profile.result_project.agent_documents.{name} must be an integer"
        )
    if not minimum <= value <= maximum:
        raise ValueError(
            f"save_profile.result_project.agent_documents.{name} must be in "
            f"[{minimum}, {maximum}]"
        )
    return value


def normalize_project_python_environment_profile(
    raw: ProjectPythonEnvironmentProfile | dict | None,
) -> ProjectPythonEnvironmentProfile:
    if isinstance(raw, ProjectPythonEnvironmentProfile):
        candidate = raw
    else:
        payload = dict(raw or {})
        candidate = ProjectPythonEnvironmentProfile(
            enabled=_project_python_environment_boolean(
                payload.get("enabled", True), name="enabled"
            ),
            manager=_project_python_environment_manager(payload.get("manager", "auto")),
            python_version=_project_python_version(
                payload.get("python_version", DEFAULT_PROJECT_PYTHON_VERSION)
            ),
            missing_component_action=_project_python_environment_missing_action(
                payload.get("missing_component_action", "ask")
            ),
            dependency_versions=_project_dependency_versions(
                payload.get(
                    "dependency_versions",
                    PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS,
                )
            ),
            create_pyproject=_project_python_environment_boolean(
                payload.get("create_pyproject", True), name="create_pyproject"
            ),
            create_requirements=_project_python_environment_boolean(
                payload.get("create_requirements", True),
                name="create_requirements",
            ),
            sync_dependencies=_project_python_environment_boolean(
                payload.get("sync_dependencies", True),
                name="sync_dependencies",
            ),
            allow_network=_project_python_environment_boolean(
                payload.get("allow_network", True), name="allow_network"
            ),
            include_target_dependencies=_project_python_environment_boolean(
                payload.get("include_target_dependencies", True),
                name="include_target_dependencies",
            ),
            include_ml_dependencies=_project_python_environment_boolean(
                payload.get("include_ml_dependencies", False),
                name="include_ml_dependencies",
            ),
            setup_timeout_seconds=_project_python_environment_integer(
                payload.get("setup_timeout_seconds", 900),
                name="setup_timeout_seconds",
                minimum=30,
                maximum=3600,
            ),
        )
    return ProjectPythonEnvironmentProfile(
        enabled=_project_python_environment_boolean(candidate.enabled, name="enabled"),
        manager=_project_python_environment_manager(candidate.manager),
        python_version=_project_python_version(candidate.python_version),
        missing_component_action=_project_python_environment_missing_action(
            candidate.missing_component_action
        ),
        dependency_versions=_project_dependency_versions(candidate.dependency_versions),
        create_pyproject=_project_python_environment_boolean(
            candidate.create_pyproject, name="create_pyproject"
        ),
        create_requirements=_project_python_environment_boolean(
            candidate.create_requirements, name="create_requirements"
        ),
        sync_dependencies=_project_python_environment_boolean(
            candidate.sync_dependencies, name="sync_dependencies"
        ),
        allow_network=_project_python_environment_boolean(
            candidate.allow_network, name="allow_network"
        ),
        include_target_dependencies=_project_python_environment_boolean(
            candidate.include_target_dependencies,
            name="include_target_dependencies",
        ),
        include_ml_dependencies=_project_python_environment_boolean(
            candidate.include_ml_dependencies,
            name="include_ml_dependencies",
        ),
        setup_timeout_seconds=_project_python_environment_integer(
            candidate.setup_timeout_seconds,
            name="setup_timeout_seconds",
            minimum=30,
            maximum=3600,
        ),
    )


def _project_python_environment_boolean(value: object, *, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(
            f"save_profile.result_project.python_environment.{name} must be a boolean"
        )
    return value


def _project_python_environment_manager(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(
            "save_profile.result_project.python_environment.manager must be a string"
        )
    normalized = value.strip().lower()
    if normalized not in _PROJECT_PYTHON_ENVIRONMENT_MANAGERS:
        raise ValueError(
            "save_profile.result_project.python_environment.manager is invalid"
        )
    return normalized


def _project_python_environment_missing_action(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(
            "save_profile.result_project.python_environment."
            "missing_component_action must be a string"
        )
    normalized = value.strip().lower()
    if normalized not in _PROJECT_PYTHON_ENVIRONMENT_MISSING_ACTIONS:
        raise ValueError(
            "save_profile.result_project.python_environment."
            "missing_component_action is invalid"
        )
    return normalized


def _project_python_version(value: object) -> str:
    normalized = _exact_pep440_version(value, name="python_version")
    parsed = Version(normalized)
    if (
        len(parsed.release) != 3
        or parsed.epoch
        or parsed.pre is not None
        or parsed.post is not None
        or parsed.dev is not None
        or parsed.local is not None
    ):
        raise ValueError(
            "save_profile.result_project.python_environment.python_version "
            "must be an exact stable major.minor.patch version"
        )
    return normalized


def _project_dependency_versions(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError(
            "save_profile.result_project.python_environment."
            "dependency_versions must be an object"
        )
    unknown = sorted(set(value) - set(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS))
    if unknown:
        raise ValueError(
            "save_profile.result_project.python_environment."
            "dependency_versions contains unknown packages: " + ", ".join(unknown)
        )
    result = dict(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS)
    for package, raw_version in value.items():
        result[package] = _exact_pep440_version(
            raw_version,
            name=f"dependency_versions.{package}",
        )
    return result


def _exact_pep440_version(value: object, *, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"save_profile.result_project.python_environment.{name} "
            "must be a non-empty version string"
        )
    text = value.strip()
    try:
        parsed = Version(text)
    except InvalidVersion as exc:
        raise ValueError(
            f"save_profile.result_project.python_environment.{name} "
            "must be an exact PEP 440 version"
        ) from exc
    return str(parsed)


def _project_python_environment_integer(
    value: object,
    *,
    name: str,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"save_profile.result_project.python_environment.{name} must be an integer"
        )
    if not minimum <= value <= maximum:
        raise ValueError(
            f"save_profile.result_project.python_environment.{name} must be in "
            f"[{minimum}, {maximum}]"
        )
    return value


def _strict_auto_start(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("save_profile.auto_start_code_agent must be a boolean")
    return value


def normalize_save_profile(raw: SaveProfile | dict | None) -> SaveProfile:
    default_profile = _effective_default_save_profile()
    if isinstance(raw, SaveProfile):
        candidate = raw
    else:
        payload = dict(raw or {})
        raw_targets = payload.get("project_target_by_mode")
        if raw is not None and not isinstance(raw_targets, dict):
            raise ValueError(
                "save_profile.project_target_by_mode is required; "
                "reset the obsolete save profile explicitly"
            )
        removed_keys = {
            "agent_document_profile",
            "project_python_environment_profile",
        }.intersection(payload)
        if removed_keys:
            raise ValueError(
                "Obsolete top-level result settings are not supported: "
                + ", ".join(sorted(removed_keys))
            )
        result_payload = payload.get("result_project")
        if result_payload is not None and not isinstance(result_payload, dict):
            raise ValueError("save_profile.result_project must be an object")
        result_payload = dict(result_payload or {})
        candidate = SaveProfile(
            project_target_by_mode=(
                dict(raw_targets)
                if isinstance(raw_targets, dict)
                else dict(default_profile.project_target_by_mode)
            ),
            code_tool_mode=str(
                payload.get("code_tool_mode") or default_profile.code_tool_mode
            ).strip()
            or default_profile.code_tool_mode,
            open_code_tool_after_save=bool(
                payload.get(
                    "open_code_tool_after_save",
                    default_profile.open_code_tool_after_save,
                )
            ),
            auto_start_code_agent=_strict_auto_start(payload.get("auto_start_code_agent", default_profile.auto_start_code_agent)),
            save_scope=str(
                payload.get("save_scope") or default_profile.save_scope
            ).strip()
            or default_profile.save_scope,
            feature_output_profile=normalize_feature_output_profile(
                payload.get("feature_output_profile")
            ),
            result_project=ResultProjectProfile(
                agent_documents=normalize_agent_document_profile(
                    result_payload.get("agent_documents")
                ),
                python_environment=normalize_project_python_environment_profile(
                    result_payload.get("python_environment")
                ),
            ),
        )

    targets = _normalize_project_targets(candidate.project_target_by_mode)
    scope = (
        candidate.save_scope
        if candidate.save_scope in _SAVE_SCOPE_IDS
        else default_profile.save_scope
    )
    code_tool_mode = str(
        candidate.code_tool_mode or default_profile.code_tool_mode
    ).strip()
    if not code_tool_mode:
        code_tool_mode = default_profile.code_tool_mode
    if code_tool_mode not in _CODE_TOOL_MODES:
        raise ValueError(
            "save_profile.code_tool_mode is unsupported: "
            f"{code_tool_mode!r}; allowed={sorted(_CODE_TOOL_MODES)}"
        )
    return SaveProfile(
        project_target_by_mode=targets,
        code_tool_mode=code_tool_mode,
        open_code_tool_after_save=bool(candidate.open_code_tool_after_save),
        auto_start_code_agent=_strict_auto_start(candidate.auto_start_code_agent),
        save_scope=scope,
        feature_output_profile=normalize_feature_output_profile(
            candidate.feature_output_profile
        ),
        result_project=ResultProjectProfile(
            agent_documents=normalize_agent_document_profile(
                candidate.result_project.agent_documents
            ),
            python_environment=normalize_project_python_environment_profile(
                candidate.result_project.python_environment
            ),
        ),
    )


def is_default_save_profile(profile: SaveProfile | dict | None) -> bool:
    return normalize_save_profile(profile) == _effective_default_save_profile()


def iter_save_target_descriptors(
    program_mode: ProgramMode | str = ProgramMode.GUI_AUTOMATION,
) -> tuple[SaveTargetDescriptor, ...]:
    """Return only project consumers that are meaningful for ProgramMode.

    General includes the GUI authoring consumers with their existing GUI
    delivery contract. Their presence does not add Industrial/UAV execution.
    """
    mode = parse_program_mode(program_mode)
    if mode is ProgramMode.GUI_AUTOMATION:
        return _SAVE_TARGETS
    if mode is ProgramMode.INDUSTRIAL:
        label, short_label = "Screph Industrial CV (OpenCV / NumPy)", "IndCV"
    elif mode is ProgramMode.UAV:
        label, short_label = "Screph UAV CV (OpenCV / NumPy)", "UAVCV"
    elif mode is ProgramMode.GROUND_ROBOTICS:
        label, short_label = "Screph Ground Robotics CV", "Ground"
    else:
        label, short_label = "Screph CV project (OpenCV / NumPy)", "CV"
    cv_descriptors = (
        _SAVE_TARGETS[0],
        replace(
            _SCREPH_CV_TARGET,
            label=label,
            short_label=short_label,
        ),
    )
    if mode is ProgramMode.GENERAL:
        return (*cv_descriptors, *_SAVE_TARGETS[1:], _ROS2_TARGET)
    if mode in (ProgramMode.INDUSTRIAL, ProgramMode.UAV):
        return (*cv_descriptors, _ROS2_TARGET)
    return cv_descriptors


def _normalize_project_targets(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError("save_profile.project_target_by_mode must be an object")
    expected_keys = {mode.value for mode in ProgramMode}
    actual_keys = {str(key) for key in raw}
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)
        unknown = sorted(actual_keys - expected_keys)
        raise ValueError(
            "save_profile.project_target_by_mode must define every ProgramMode: "
            f"missing={missing} unknown={unknown}"
        )
    normalized: dict[str, str] = {}
    for mode in ProgramMode:
        target = str(raw.get(mode.value) or "").strip()
        if target not in PROJECT_CONSUMER_IDS:
            raise ValueError(
                "Unknown project consumer preference: "
                f"program_mode={mode.value} target={target!r} "
                f"known={sorted(PROJECT_CONSUMER_IDS)}"
            )
        normalized[mode.value] = target
    return normalized


def get_save_target_descriptor(
    target_id: str | None,
    *,
    program_mode: ProgramMode | str = ProgramMode.GUI_AUTOMATION,
) -> SaveTargetDescriptor:
    normalized = str(target_id or "").strip()
    require_project_consumer(program_mode, normalized)
    descriptors = iter_save_target_descriptors(program_mode)
    for descriptor in descriptors:
        if descriptor.id == normalized:
            return descriptor
    raise ValueError(
        "Project target is not available for ProgramMode: "
        f"program_mode={parse_program_mode(program_mode).value} "
        f"project_target={normalized!r}"
    )


def project_target_for_program_mode(
    profile: SaveProfile | dict | None,
    program_mode: ProgramMode | str,
) -> str:
    """Return the explicitly configured project target for one ProgramMode."""
    normalized = normalize_save_profile(profile)
    mode = parse_program_mode(program_mode)
    return normalized.project_target_by_mode[mode.value]


def saving_prepares_environment(
    profile: SaveProfile | dict | None,
    program_mode: ProgramMode | str,
) -> bool:
    """Whether Save also builds or checks the Python environment of the project."""
    normalized = normalize_save_profile(profile)
    # ROS 2 uses its external environment; Save installs nothing for it.
    return (
        normalized.result_project.python_environment.enabled
        and project_target_for_program_mode(normalized, program_mode) != SAVE_TARGET_ROS2
    )


def iter_code_tool_options() -> list[tuple[str, str]]:
    items = list(_EDITOR_BASE_OPTIONS)
    items.insert(0, ("Screph Code", CODEGEN_MODE))
    return [(translate("SelectorMessages", "Не открывать редактор"), "none"), *items]


def iter_feature_output_mode_options() -> tuple[tuple[str, str], ...]:
    return (
        ("Full", "full"),
        ("Compact", "compact"),
        ("Automation", "automation"),
        ("LLM", "llm"),
        ("Debug", "debug"),
    )


def iter_feature_coordinate_space_options() -> tuple[tuple[str, str], ...]:
    return (
        ("Screenshot", "screenshot_raw_px"),
        ("Canvas", "canvas_logical_px"),
        ("Screen", "screen_physical_px"),
        ("Screen logical", "screen_logical_px"),
        ("Window", "window_logical_px"),
    )


def iter_feature_color_format_options() -> tuple[tuple[str, str], ...]:
    return (
        ("RGB", "rgb"),
        ("HEX", "hex"),
        ("HSV", "hsv"),
    )


def iter_agent_document_detail_options() -> tuple[tuple[str, str], ...]:
    return (
        ("Compact", "compact"),
        ("Balanced", "balanced"),
        ("Audit", "audit"),
    )


def iter_project_python_environment_manager_options() -> tuple[tuple[str, str], ...]:
    return (
        (translate("SelectorMessages", "Автоматически: uv, иначе venv"), "auto"),
        (translate("SelectorMessages", "uv: общий runtime-профиль"), "uv"),
        (translate("SelectorMessages", "venv: общий runtime-профиль"), "venv"),
    )


def iter_project_python_missing_component_action_options() -> tuple[
    tuple[str, str], ...
]:
    return (
        (translate("SelectorMessages", "Спрашивать перед загрузкой"), "ask"),
        (translate("SelectorMessages", "Автоматически устанавливать"), "install"),
        (translate("SelectorMessages", "Не устанавливать"), "fail"),
    )


def iter_project_runtime_dependency_version_options() -> tuple[
    tuple[str, str, str], ...
]:
    labels = {
        "numpy": "NumPy",
        "Pillow": "Pillow",
        "opencv-python": "OpenCV",
        "pytesseract": "pytesseract",
        "PyAutoGUI": "PyAutoGUI",
        "mss": "MSS",
        "pywin32": "pywin32",
        "defusedxml": "defusedxml",
        "hidapi": "hidapi",
        "torch": "PyTorch",
        "torchvision": "TorchVision",
        "pytorch-ignite": "PyTorch Ignite",
        "ultralytics": "Ultralytics",
        "ultralytics-thop": "Ultralytics THOP",
        "lap": "lap",
        "timm": "timm",
        "einops": "einops",
        "transformers": "Transformers",
        "tokenizers": "Tokenizers",
        "huggingface-hub": "Hugging Face Hub",
        "jsonschema": "jsonschema",
        "referencing": "referencing",
    }
    return tuple(
        (package, labels[package], version)
        for package, version in PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS.items()
    )


def get_code_tool_display_name(mode: str | None) -> str:
    normalized = str(mode or "").strip().lower()
    if normalized == "none":
        return "none"
    for label, entry_mode in iter_code_tool_options():
        if str(entry_mode or "").strip().lower() == normalized:
            return str(label or entry_mode or "").strip()
    return str(mode or "").strip() or "none"


def get_code_tool_short_token(mode: str | None) -> str:
    normalized = str(mode or "").strip().lower()
    if normalized == "none":
        return "none"
    if normalized == "codegen":
        return "SCode"
    if normalized == "pearai":
        return "Pear"
    if normalized == "codex_cli":
        return "CWin"
    if normalized == "codex_vscode":
        return "Codex"
    if normalized == "trae":
        return "Trae"
    display_name = get_code_tool_display_name(normalized)
    return (display_name[:5] or "tool").strip() or "tool"


def get_scope_label(scope_id: str | None) -> str:
    normalized = str(scope_id or "").strip()
    if normalized == SAVE_SCOPE_SUBPROJECT:
        return translate("SelectorMessages", "В подпроект")
    if normalized == SAVE_SCOPE_ASK:
        return translate("SelectorMessages", "Всегда спрашивать")
    return translate("SelectorMessages", "В текущий проект")


def get_scope_short_token(scope_id: str | None) -> str:
    normalized = str(scope_id or "").strip()
    if normalized == SAVE_SCOPE_SUBPROJECT:
        return "sub"
    if normalized == SAVE_SCOPE_ASK:
        return "ask"
    return "cur"


def get_post_save_short_token(enabled: bool) -> str:
    return "auto" if bool(enabled) else "manual"


def format_save_profile_view(
    profile: SaveProfile | dict | None,
    *,
    program_mode: ProgramMode | str = ProgramMode.GUI_AUTOMATION,
) -> tuple[str, str, str]:
    normalized = normalize_save_profile(profile)
    project_target = project_target_for_program_mode(normalized, program_mode)
    if project_target not in project_consumers_for_mode(program_mode):
        from PySide6.QtCore import QCoreApplication

        return (
            QCoreApplication.translate("ToolsPanel", "Недоступная среда: {}")
            .format(project_target),
            QCoreApplication.translate("ToolsPanel", "Выберите совместимую среду или верните режим"),
            QCoreApplication.translate("ToolsPanel", "Изменить..."),
        )
    target = get_save_target_descriptor(
        project_target,
        program_mode=program_mode,
    )
    line1 = (
        f"{target.short_label} · {get_code_tool_short_token(normalized.code_tool_mode)}"
    )
    line2 = (
        f"{get_post_save_short_token(normalized.open_code_tool_after_save)} · "
        f"{get_scope_short_token(normalized.save_scope)}"
    )
    from PySide6.QtCore import QCoreApplication

    return line1, line2, QCoreApplication.translate("ToolsPanel", "Изменить...")


def build_save_profile_preview(
    profile: SaveProfile | dict | None,
    *,
    project_name: str = "project",
    program_mode: ProgramMode | str = ProgramMode.GUI_AUTOMATION,
) -> dict[str, object]:
    normalized = normalize_save_profile(profile)
    project_target = project_target_for_program_mode(normalized, program_mode)
    target = get_save_target_descriptor(
        project_target,
        program_mode=program_mode,
    )
    json_name = f"{project_name}.json"
    source_prefix = "SCREPH_SOURCE_PROJECT"
    materials_prefix = f"{source_prefix}/{project_artifact_dir_name(json_name)}"
    files: list[str] = [
        json_name,
        "AGENT_INSTRUCTIONS.md",
        f"{source_prefix}/{json_name}",
        f"{materials_prefix}/**",
    ]
    if project_target == SAVE_TARGET_SCREPH_AUTOMATE:
        files.append("main.py")
    elif project_target == SAVE_TARGET_PYAUTOGUI:
        files.append("main.py")
    elif project_target == SAVE_TARGET_ROS2:
        files.extend(["src/screph_cv_node/**", "ROS_PACKAGE.json", "ROS_PACKAGE.md"])
    if target.open_result_kind == "automation_manager":
        open_result_label = translate("SelectorMessages", "Запуск и проверка")
    elif target.open_result_kind == "cv_workspace":
        open_result_label = translate("SelectorMessages", "встроенную CV-среду Screph")
    elif target.open_result_kind == "main_py":
        open_result_label = "main.py"
    else:
        open_result_label = translate("SelectorMessages", "папку проекта")

    post_save_label = (
        get_code_tool_display_name(normalized.code_tool_mode)
        if normalized.open_code_tool_after_save and normalized.code_tool_mode != "none"
        else translate("SelectorMessages", "не будет открыт")
    )

    from screen_selector.selector.persistence.agent_document_adapter import AGENT_DOCUMENT_RELATIVE_ROOT

    agent_document_root = AGENT_DOCUMENT_RELATIVE_ROOT.as_posix()
    agent_profile = normalized.result_project.agent_documents
    if agent_profile.enabled:
        files.extend(
            [
                (
                    f"{materials_prefix}/{agent_document_root}/"
                    "generations/<projection-id>/agent_context.json"
                ),
                f"{materials_prefix}/{agent_document_root}/current.json",
                f"{materials_prefix}/{agent_document_root}/archive/sha256/**",
            ]
        )

    python_environment_profile = normalized.result_project.python_environment
    if python_environment_profile.enabled and project_target != SAVE_TARGET_ROS2:
        if python_environment_profile.create_pyproject:
            files.append("pyproject.toml")
        if python_environment_profile.create_requirements:
            files.append("requirements.txt")
        files.extend(
            [
                translate("SelectorMessages", "uv.toml / uv.lock (для backend uv)"),
                translate("SelectorMessages", ".venv -> общий runtime-профиль и локальный overlay"),
                ".screph/python-environment.json",
            ]
        )

    return {
        "files": files,
        "open_result_label": open_result_label,
        "post_save_label": post_save_label,
        "project_name": project_name,
        "primary_filename": target.primary_filename,
        "feature_output_profile": asdict(normalized.feature_output_profile),
        "result_project": {
            "agent_documents": asdict(agent_profile),
            "python_environment": {
                **asdict(python_environment_profile),
                "external_ros": project_target == SAVE_TARGET_ROS2,
            },
        },
    }


def get_save_strategy_for_profile(
    profile: SaveProfile | dict | None,
    *,
    program_mode: ProgramMode | str = ProgramMode.GUI_AUTOMATION,
) -> SaveStrategy:
    normalized = normalize_save_profile(profile)
    project_target = project_target_for_program_mode(normalized, program_mode)
    get_save_target_descriptor(project_target, program_mode=program_mode)
    if project_target == SAVE_TARGET_SCREPH_AUTOMATE:
        return InputEmulationSaveStrategy()
    if project_target == SAVE_TARGET_PYAUTOGUI:
        return PyAutoGuiSaveStrategy()
    if project_target == SAVE_TARGET_SCREPH_CV:
        return ScrephCvSaveStrategy()
    if project_target == SAVE_TARGET_ROS2:
        from ros_integration.save_strategy import Ros2SaveStrategy

        return Ros2SaveStrategy()
    return BasicSaveStrategy()


def resolve_open_result_kind(
    profile: SaveProfile | dict | None,
    *,
    program_mode: ProgramMode | str = ProgramMode.GUI_AUTOMATION,
) -> str:
    # Opening an existing code file/folder is observation, not a new delivery.
    # Runtime consumers keep their own start/preflight gates in Workbench.
    return get_save_target_descriptor(
        project_target_for_program_mode(profile, program_mode),
        program_mode=ProgramMode.GENERAL,
    ).open_result_kind
