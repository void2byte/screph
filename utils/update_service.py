"""
Helpers for locating and launching the Qt Installer Framework maintenance tool.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from pathlib import Path
from typing import Optional

import requests
from defusedxml import ElementTree as ET

from utils.app_paths import get_install_root
from utils.app_version import load_version_info, normalize_update_version
from utils.environment import is_auto_update_enabled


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


try:
    from packaging.version import InvalidVersion, Version
except Exception:  # pragma: no cover - optional dependency
    InvalidVersion = ValueError
    Version = None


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
    return update_repository_url.rstrip("/") + "/Updates.xml"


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
        root = ET.fromstring(components_file.read_text(encoding="utf-8"))
    except (OSError, ET.ParseError) as exc:
        logger.warning("Failed to read installed IFW components from %s: %s", components_file, exc)
        return {}

    return _extract_package_versions(_iter_installed_packages(root))


def _extract_latest_version(root: ET.Element, package_name: str) -> Optional[str]:
    fallback_version: Optional[str] = None

    for package_node in _iter_package_updates(root):
        current_name = _child_text(package_node, "Name")
        current_version = _child_text(package_node, "Version")
        if not current_version:
            continue
        if current_name == package_name:
            return current_version
        if fallback_version is None:
            fallback_version = current_version

    application_version = _child_text(root, "ApplicationVersion")
    return application_version or fallback_version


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
    response = requests.get(
        updates_xml_url,
        headers={"User-Agent": f"Screph/{current_version} update-check"},
        timeout=timeout_sec,
    )
    response.raise_for_status()
    return response.content


def _fallback_version_key(version: str) -> tuple[tuple[int, object], ...]:
    parts: list[tuple[int, object]] = []
    for token in re.split(r"[\.\-_+]", version):
        if not token:
            continue
        if token.isdigit():
            parts.append((0, int(token)))
        else:
            parts.append((1, token.lower()))
    return tuple(parts or [(0, 0)])


def is_version_newer(candidate_version: str, current_version: str) -> bool:
    if Version is not None:
        try:
            return Version(candidate_version) > Version(current_version)
        except InvalidVersion:
            pass

    left = _fallback_version_key(candidate_version)
    right = _fallback_version_key(current_version)
    for candidate_part, current_part in zip_longest(left, right, fillvalue=(0, 0)):
        if candidate_part > current_part:
            return True
        if candidate_part < current_part:
            return False
    return False


def check_for_updates(
    timeout_sec: float = 5.0,
    package_name: str = PRIMARY_PACKAGE_NAME,
) -> UpdateCheckResult:
    state = get_update_manager_state()
    repository_url = state.update_repository_url.strip()

    if not repository_url:
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message="URL репозитория обновлений не задан.",
        )

    updates_xml_url = _updates_xml_url(repository_url)
    try:
        payload = _fetch_updates_xml_payload(
            updates_xml_url,
            state.version,
            timeout_sec,
        )
    except requests.RequestException as exc:
        logger.warning("Failed to fetch Updates.xml from %s: %s", updates_xml_url, exc)
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=f"Не удалось получить Updates.xml: {exc}",
        )
    except Exception as exc:
        logger.warning("Unexpected update check failure for %s: %s", updates_xml_url, exc)
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=f"Ошибка проверки обновлений: {exc}",
        )

    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        logger.warning("Failed to parse Updates.xml from %s: %s", updates_xml_url, exc)
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message=f"Updates.xml содержит некорректный XML: {exc}",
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

    latest_version = _extract_latest_version(root, package_name)
    if not latest_version:
        return UpdateCheckResult(
            current_version=state.version,
            latest_version=None,
            update_repository_url=repository_url,
            package_name=package_name,
            is_update_available=False,
            error_message="В Updates.xml не найдена версия пакета обновлений.",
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
    if not is_auto_update_enabled():
        return False, "Автообновления отключены окружением."

    if not settings_manager.get_setting(
        "updates.auto_check_on_startup", True, expected_type=bool
    ):
        return False, "Автопроверка обновлений отключена в настройках."

    if find_maintenance_tool() is None:
        return False, "Maintenance Tool недоступен для текущего запуска."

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
        return True, "Проверка обновлений еще не выполнялась."

    next_allowed_check = last_checked_at + timedelta(hours=interval_hours)
    if datetime.now(timezone.utc) < next_allowed_check:
        return (
            False,
            f"Следующая автопроверка доступна после {next_allowed_check.isoformat()}.",
        )

    return True, "Автопроверка обновлений разрешена."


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


def _detached_creation_flags() -> int:
    flags = 0
    for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
        flags |= int(getattr(subprocess, name, 0))
    return flags


def _powershell_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def schedule_update_manager_launch(
    delay_seconds: int = 2,
    *,
    start_updater: bool = True,
) -> tuple[bool, str]:
    tool_path = find_maintenance_tool()
    command = build_update_manager_command(
        tool_path,
        start_updater=start_updater,
    )
    if tool_path is None or command is None:
        return (
            False,
            "Maintenance Tool не найден рядом с установленным приложением.",
        )

    if os.name != "nt":
        try:
            subprocess.Popen(command, cwd=str(tool_path.parent))
        except Exception as exc:
            logger.error("Failed to launch maintenance tool: %s", exc, exc_info=True)
            return False, f"Не удалось запустить менеджер обновлений: {exc}"
        return True, f"Запущен менеджер обновлений: {tool_path}"

    delay_seconds = max(1, int(delay_seconds))
    argument_list = ""
    if len(command) > 1:
        argument_list = (
            f" -ArgumentList {_powershell_quote(' '.join(command[1:]))}"
        )

    powershell_command = (
        f"Start-Sleep -Seconds {delay_seconds}; "
        f"Start-Process -FilePath {_powershell_quote(str(tool_path))}"
        f"{argument_list} "
        f"-WorkingDirectory {_powershell_quote(str(tool_path.parent))}"
    )

    try:
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                powershell_command,
            ],
            cwd=str(tool_path.parent),
            creationflags=_detached_creation_flags(),
        )
    except Exception as exc:
        logger.error("Failed to schedule maintenance tool launch: %s", exc, exc_info=True)
        return False, f"Не удалось подготовить запуск менеджера обновлений: {exc}"

    return True, f"Запланирован запуск менеджера обновлений: {tool_path}"


def open_update_manager() -> tuple[bool, str]:
    tool_path = find_maintenance_tool()
    command = build_update_manager_command(tool_path, start_updater=True)
    if tool_path is None or command is None:
        return (
            False,
            "Maintenance Tool не найден рядом с установленным приложением.",
        )

    try:
        subprocess.Popen(command, cwd=str(tool_path.parent))
    except Exception as exc:
        logger.error("Failed to launch maintenance tool: %s", exc, exc_info=True)
        return False, f"Не удалось запустить менеджер обновлений: {exc}"

    return True, f"Запущен менеджер обновлений: {tool_path}"
