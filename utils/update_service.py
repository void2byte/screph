"""
Helpers for locating and launching the Qt Installer Framework maintenance tool.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from packaging.version import InvalidVersion, Version

from utils.app_paths import get_install_root
from utils.app_version import load_version_info, normalize_update_version
from utils.environment import is_auto_update_enabled
from utils.installation_telemetry import is_official_release_url, report_client_event
from utils.server_client import ServerClientError, fetch_url_bytes, join_url_path
from utils.update_launcher import launch_maintenance_tool
from screph_process.platform_support import current_platform
from screph_process.messages import translate


logger = logging.getLogger(__name__)


MAINTENANCE_TOOL_CANDIDATES = (
    "uninstall.exe",
    "MaintenanceTool.exe",
    "maintenancetool.exe",
)
START_UPDATER_ARGUMENT = "--start-updater"
PRIMARY_PACKAGE_NAME = os.environ.get(
    "SCREPH_PRIMARY_PACKAGE", "com.screph.boteye"
).strip() or "com.screph.boteye"
COMPONENTS_FILE_NAME = "components.xml"
DEFAULT_UPDATE_CHECK_DELAY_MS = 4000
DEFAULT_UPDATE_CHECK_INTERVAL_HOURS = 24
MAX_UPDATES_XML_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class UpdateManagerState:
    version: str
    channel: str
    update_repository_url: str
    maintenance_tool_path: Optional[Path]

    @property
    def is_available(self) -> bool:
        return self.maintenance_tool_path is not None


@dataclass(frozen=True)
class UpdateCheckResult:
    current_version: str
    latest_version: Optional[str]
    update_repository_url: str
    package_name: str
    is_update_available: bool
    error_message: Optional[str] = None
    package_title: str = ""
    prompt_token: str = ""
    available_updates: tuple["ComponentUpdateInfo", ...] = ()

    @property
    def checked_successfully(self) -> bool:
        return self.error_message is None


@dataclass(frozen=True)
class PackageVersionInfo:
    package_name: str
    version: str
    title: str = ""


@dataclass(frozen=True)
class ComponentUpdateInfo:
    package_name: str
    current_version: str
    available_version: str
    title: str = ""


def find_maintenance_tool() -> Optional[Path]:
    if current_platform() != "windows":
        return None
    roots: list[Path] = [get_install_root()]

    env_install_dir = os.environ.get("SCREPH_INSTALL_DIR", "").strip()
    if env_install_dir:
        roots.append(Path(env_install_dir).expanduser())

    seen: set[Path] = set()
    for root in roots:
        root = root.resolve()
        if root in seen:
            continue
        seen.add(root)
        for name in MAINTENANCE_TOOL_CANDIDATES:
            candidate = root / name
            if candidate.exists() and candidate.is_file():
                return candidate
    return None


def get_update_manager_state() -> UpdateManagerState:
    version_info = load_version_info()
    return UpdateManagerState(
        version=version_info.version,
        channel=version_info.channel,
        update_repository_url=version_info.update_repository_url,
        maintenance_tool_path=find_maintenance_tool(),
    )


def _unique_paths(paths: list[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        try:
            normalized = str(path.expanduser().resolve())
        except Exception:
            normalized = str(path)
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(path)
    return unique


def _components_file_candidates() -> list[Path]:
    candidates: list[Path] = []

    override = os.environ.get("SCREPH_COMPONENTS_FILE", "").strip()
    if override:
        candidates.append(Path(override).expanduser())

    install_root = get_install_root()
    candidates.append(install_root / COMPONENTS_FILE_NAME)

    env_install_dir = os.environ.get("SCREPH_INSTALL_DIR", "").strip()
    if env_install_dir:
        candidates.append(Path(env_install_dir).expanduser() / COMPONENTS_FILE_NAME)

    maintenance_tool = find_maintenance_tool()
    if maintenance_tool is not None:
        candidates.append(maintenance_tool.parent / COMPONENTS_FILE_NAME)

    return _unique_paths(candidates)


def resolve_components_file_path() -> Optional[Path]:
    for candidate in _components_file_candidates():
        try:
            if candidate.is_file():
                return candidate
        except Exception:
            continue
    return None


def _updates_xml_url(update_repository_url: str) -> str:
    return join_url_path(update_repository_url, "Updates.xml")


def _strip_namespace(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(node: ET.Element, child_name: str) -> str:
    for child in node:
        if _strip_namespace(child.tag) == child_name:
            return (child.text or "").strip()
    return ""


def _iter_package_updates(root: ET.Element):
    for node in root.iter():
        if _strip_namespace(node.tag) == "PackageUpdate":
            yield node


def _iter_installed_packages(root: ET.Element):
    for node in root.iter():
        if _strip_namespace(node.tag) == "Package":
            yield node


def _extract_package_versions(
    nodes,
) -> dict[str, PackageVersionInfo]:
    packages: dict[str, PackageVersionInfo] = {}
    for package_node in nodes:
        current_name = _child_text(package_node, "Name")
        current_version = _child_text(package_node, "Version")
        if not current_name or not current_version:
            continue
        packages[current_name] = PackageVersionInfo(
            package_name=current_name,
            version=current_version,
            title=_child_text(package_node, "DisplayName")
            or _child_text(package_node, "Title"),
        )
    return packages


def get_installed_package_versions() -> dict[str, PackageVersionInfo]:
    components_file = resolve_components_file_path()
    if components_file is None:
        return {}

    try:
        with components_file.open("rb") as stream:
            payload = stream.read(MAX_UPDATES_XML_BYTES + 1)
        if len(payload) > MAX_UPDATES_XML_BYTES:
            raise ValueError("Installed components XML exceeds the size limit")
        root = ET.fromstring(payload)
    except (OSError, ValueError, ET.ParseError, DefusedXmlException) as exc:
        logger.warning("Failed to read installed IFW components from %s: %s", components_file, exc)
        return {}

    return _extract_package_versions(_iter_installed_packages(root))


def _extract_latest_version(root: ET.Element, package_name: str) -> Optional[str]:
    for package_node in _iter_package_updates(root):
        current_name = _child_text(package_node, "Name")
        current_version = _child_text(package_node, "Version")
        if not current_version:
            continue
        if current_name == package_name:
            return current_version
    return None


def _extract_repository_package_versions(root: ET.Element) -> dict[str, PackageVersionInfo]:
    return _extract_package_versions(_iter_package_updates(root))


def _resolve_tracked_package_names(
    installed_packages: dict[str, PackageVersionInfo],
    primary_package_name: str,
) -> tuple[str, ...]:
    raw_names = os.environ.get("SCREPH_UPDATE_PACKAGE_NAMES", "").strip()
    if raw_names:
        selected = [
            name.strip()
            for name in raw_names.split(",")
            if str(name or "").strip()
        ]
        if selected:
            return tuple(dict.fromkeys(selected))

    normalized_primary = str(primary_package_name or "").strip()
    if not normalized_primary:
        return ()

    if installed_packages:
        prefix = normalized_primary + "."
        matches = sorted(
            name
            for name in installed_packages
            if name == normalized_primary or name.startswith(prefix)
        )
        if matches:
            return tuple(matches)

    return (normalized_primary,)


def _build_component_updates(
    installed_packages: dict[str, PackageVersionInfo],
    repository_packages: dict[str, PackageVersionInfo],
    tracked_package_names: tuple[str, ...],
) -> list[ComponentUpdateInfo]:
    updates: list[ComponentUpdateInfo] = []
    for package_name in tracked_package_names:
        installed = installed_packages.get(package_name)
        if installed is None:
            continue

        candidate = repository_packages.get(package_name)
        if candidate is None or not candidate.version:
            continue

        if not is_version_newer(candidate.version, installed.version):
            continue

        updates.append(
            ComponentUpdateInfo(
                package_name=package_name,
                current_version=installed.version,
                available_version=candidate.version,
                title=candidate.title or installed.title,
            )
        )
    return updates


def _select_preferred_component_update(
    updates: list[ComponentUpdateInfo],
) -> Optional[ComponentUpdateInfo]:
    preferred: Optional[ComponentUpdateInfo] = None
    for item in updates:
        if preferred is None or is_version_newer(
            item.available_version,
            preferred.available_version,
        ):
            preferred = item
    return preferred


def _build_update_prompt_token(updates: list[ComponentUpdateInfo]) -> str:
    if not updates:
        return ""
    parts = [
        f"{item.package_name}={item.available_version}"
        for item in sorted(updates, key=lambda entry: entry.package_name)
    ]
    return "|".join(parts)


def _fetch_updates_xml_payload(
    updates_xml_url: str,
    current_version: str,
    timeout_sec: float,
) -> bytes:
    return fetch_url_bytes(
        url=updates_xml_url,
        label="Updates.xml",
        max_bytes=MAX_UPDATES_XML_BYTES,
        timeout_sec=timeout_sec,
        user_agent=f"Screph/{current_version} update-check",
    )


def is_version_newer(candidate_version: str, current_version: str) -> bool:
    try:
        return Version(candidate_version) > Version(current_version)
    except InvalidVersion:
        logger.warning("Cannot compare invalid update versions: %r, %r", candidate_version, current_version)
        return False


def check_for_updates(
    timeout_sec: float = 5.0,
    package_name: str = PRIMARY_PACKAGE_NAME,
) -> UpdateCheckResult:
    state = get_update_manager_state()
    repository_url = state.update_repository_url.strip()

    if current_platform() != "windows":
        from PySide6.QtCore import QCoreApplication

        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url="",
            package_name=package_name,
            is_update_available=False,
            error_message=QCoreApplication.translate(
                "UpdateService", "Обновление через установщик пока доступно только в Windows."
            ),
        )

    if not repository_url:
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=translate("ApplicationMessages", "URL репозитория обновлений не задан."),
        )

    updates_xml_url = _updates_xml_url(repository_url)
    try:
        payload = _fetch_updates_xml_payload(
            updates_xml_url,
            state.version,
            timeout_sec,
        )
    except ServerClientError as exc:
        logger.warning("Failed to fetch Updates.xml from %s: %s", updates_xml_url, exc)
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=translate(
                "ApplicationMessages",
                "Не удалось получить Updates.xml: {exc}",
            ).format(exc=exc),
        )
    except Exception as exc:
        logger.warning("Unexpected update check failure for %s: %s", updates_xml_url, exc)
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=translate(
                "ApplicationMessages",
                "Ошибка проверки обновлений: {exc}",
            ).format(exc=exc),
        )

    # An unreachable/offline repository and a custom repository do not cause
    # a second, unrelated request to the official observation endpoint.
    if is_official_release_url(repository_url):
        report_client_event("update_check", version=state.version)

    try:
        root = ET.fromstring(payload)
    except (ET.ParseError, DefusedXmlException) as exc:
        logger.warning("Failed to parse Updates.xml from %s: %s", updates_xml_url, exc)
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=translate(
                "ApplicationMessages",
                "Updates.xml содержит некорректный XML: {exc}",
            ).format(exc=exc),
        )

    repository_packages = _extract_repository_package_versions(root)
    installed_packages = get_installed_package_versions()
    tracked_package_names = _resolve_tracked_package_names(
        installed_packages,
        package_name,
    )
    component_updates = _build_component_updates(
        installed_packages,
        repository_packages,
        tracked_package_names,
    )
    preferred_component_update = _select_preferred_component_update(component_updates)
    if preferred_component_update is not None:
        return UpdateCheckResult(
            current_version=preferred_component_update.current_version,
            latest_version=preferred_component_update.available_version,
            update_repository_url=repository_url,
            package_name=preferred_component_update.package_name,
            is_update_available=True,
            package_title=preferred_component_update.title,
            prompt_token=_build_update_prompt_token(component_updates),
            available_updates=tuple(component_updates),
        )

    if installed_packages:
        # Component versions are authoritative when an IFW inventory is present.
        # A differently versioned meta-package is not an installed component update.
        return UpdateCheckResult(
            current_version=state.version, latest_version=None,
            update_repository_url=repository_url, package_name=package_name,
            is_update_available=False,
        )

    latest_version = _extract_latest_version(root, package_name)
    if not latest_version:
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=translate(
                "ApplicationMessages",
                "В Updates.xml не найдена версия пакета обновлений.",
            ),
        )

    try:
        Version(latest_version)
        Version(state.version)
    except InvalidVersion as exc:
        return UpdateCheckResult(
            current_version=state.version, latest_version=latest_version,
            update_repository_url=repository_url, package_name=package_name,
            is_update_available=False, error_message=translate(
                "ApplicationMessages",
                "Некорректная версия обновления: {exc}",
            ).format(exc=exc),
        )
    normalized_latest_version = normalize_update_version(latest_version)
    normalized_current_version = normalize_update_version(state.version)

    return UpdateCheckResult(
        current_version=state.version,
        latest_version=normalized_latest_version,
        update_repository_url=repository_url,
        package_name=package_name,
        is_update_available=is_version_newer(
            normalized_latest_version,
            normalized_current_version,
        ),
        package_title=repository_packages.get(package_name, PackageVersionInfo(package_name, "", "")).title,
        prompt_token=normalized_latest_version,
    )


def _safe_positive_int(value: object, default: int) -> int:
    try:
        parsed = int(value)
    except Exception:
        return default
    return parsed if parsed > 0 else default


def get_startup_update_check_delay_ms(settings_manager) -> int:
    configured = settings_manager.get_setting(
        "updates.startup_delay_ms",
        DEFAULT_UPDATE_CHECK_DELAY_MS,
        expected_type=int,
    )
    return min(max(_safe_positive_int(configured, DEFAULT_UPDATE_CHECK_DELAY_MS), 500), 60000)


def _parse_timestamp(raw_value: str) -> Optional[datetime]:
    normalized = raw_value.strip()
    if not normalized:
        return None
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def should_run_startup_update_check(settings_manager) -> tuple[bool, str]:
    if current_platform() != "windows":
        return False, "unsupported_platform"
    if not is_auto_update_enabled():
        return False, translate("ApplicationMessages", "Автообновления отключены окружением.")

    if not settings_manager.get_setting(
        "updates.auto_check_on_startup", True, expected_type=bool
    ):
        return False, translate(
            "ApplicationMessages",
            "Автопроверка обновлений отключена в настройках.",
        )

    if find_maintenance_tool() is None:
        return False, translate(
            "ApplicationMessages",
            "Maintenance Tool недоступен для текущего запуска.",
        )

    interval_hours = _safe_positive_int(
        settings_manager.get_setting(
            "updates.check_interval_hours",
            DEFAULT_UPDATE_CHECK_INTERVAL_HOURS,
            expected_type=int,
        ),
        DEFAULT_UPDATE_CHECK_INTERVAL_HOURS,
    )
    last_checked_raw = str(
        settings_manager.get_setting(
            "updates.last_auto_check_at", "", expected_type=str
        )
        or ""
    )
    last_checked_at = _parse_timestamp(last_checked_raw)
    if last_checked_at is None:
        return True, translate("ApplicationMessages", "Проверка обновлений еще не выполнялась.")

    next_allowed_check = last_checked_at + timedelta(hours=interval_hours)
    if datetime.now(timezone.utc) < next_allowed_check:
        return (
            False,
            translate(
                "ApplicationMessages",
                "Следующая автопроверка доступна после {isoformat}.",
            ).format(isoformat=next_allowed_check.isoformat()),
        )

    return True, translate("ApplicationMessages", "Автопроверка обновлений разрешена.")


def mark_startup_update_check_completed(
    settings_manager, checked_at: Optional[datetime] = None
) -> None:
    timestamp = checked_at or datetime.now(timezone.utc)
    settings_manager.set_setting("updates.last_auto_check_at", timestamp.isoformat())


def should_prompt_for_update(settings_manager, latest_version: Optional[str]) -> bool:
    if not latest_version:
        return False

    last_prompted = str(
        settings_manager.get_setting(
            "updates.last_prompted_version", "", expected_type=str
        )
        or ""
    ).strip()
    return last_prompted != latest_version


def remember_prompted_update_version(settings_manager, latest_version: Optional[str]) -> None:
    settings_manager.set_setting("updates.last_prompted_version", latest_version or "")


def build_update_manager_command(
    tool_path: Optional[Path] = None,
    *,
    start_updater: bool = True,
) -> list[str] | None:
    resolved_tool_path = tool_path or find_maintenance_tool()
    if resolved_tool_path is None:
        return None

    command = [str(resolved_tool_path)]
    if start_updater:
        command.append(START_UPDATER_ARGUMENT)
    return command


def launch_update_manager(
    *,
    start_updater: bool = True,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[bool, str]:
    tool_path = find_maintenance_tool()
    command = build_update_manager_command(
        tool_path,
        start_updater=start_updater,
    )
    if tool_path is None or command is None:
        return (
            False,
            translate(
                "ApplicationMessages",
                "Maintenance Tool не найден рядом с установленным приложением.",
            ),
        )

    return launch_maintenance_tool(
        tool_path,
        command[1:],
        checkpoint=checkpoint,
    )


def open_update_manager() -> tuple[bool, str]:
    tool_path = find_maintenance_tool()
    command = build_update_manager_command(tool_path, start_updater=True)
    if tool_path is None or command is None:
        return (
            False,
            translate(
                "ApplicationMessages",
                "Maintenance Tool не найден рядом с установленным приложением.",
            ),
        )

    return launch_maintenance_tool(tool_path, command[1:])
