from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Iterable, Optional

from ide_interaction.code_interaction import CodeInteractionBase
from ide_interaction.launcher_settings import (
    CONSENT_ACCEPTED,
    CONSENT_DECLINED,
    PEARAI_NAMESPACE,
    load_bridge_extension_consent,
    load_launcher_workspace,
    load_pearai_launcher_settings,
    save_bridge_extension_consent,
)
from screph_process.messages import translate


PEARAI_DOWNLOAD_URL = "https://trypear.ai"

logger = logging.getLogger(__name__)


@dataclass
class PearAIConfig:
    executable_path: Optional[str] = None
    locale: Optional[str] = None
    extra_args: tuple[str, ...] = ()


def _path_key(path_value: Path | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path_value)))


def _same_path(left: Path | str, right: Path | str) -> bool:
    return _path_key(left) == _path_key(right)


def _sanitize_pearai_extra_args(args: Iterable[str]) -> tuple[str, ...]:
    sanitized: list[str] = []
    for raw_arg in args:
        arg = str(raw_arg or "").strip()
        if not arg:
            continue
        normalized = arg.lower()
        if normalized == "--reuse-window":
            logger.warning(
                "PearAI extra arg --reuse-window removed: PearAI must "
                "open in the Screph project workspace."
            )
            continue
        if normalized == "--new-window":
            continue
        sanitized.append(arg)
    return tuple(sanitized)


def _find_executable_in_directory(base: Path) -> Optional[str]:
    try:
        base = Path(base)
    except Exception:
        return None
    candidates = [
        base / "PearAI.exe",
        base / "pearai.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def _find_pearai_in_installed_programs() -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        import winreg  # type: ignore[import]
    except Exception:
        return None

    subkey_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    hives = []
    try:
        access_64 = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        access_32 = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_32KEY", 0)
        hives.append((winreg.HKEY_LOCAL_MACHINE, access_64))
        hives.append((winreg.HKEY_LOCAL_MACHINE, access_32))
    except Exception:
        hives.append((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ))
    try:
        hives.append((winreg.HKEY_CURRENT_USER, winreg.KEY_READ))
    except Exception:
        pass

    def iter_subkeys(root_key, access_flag):
        try:
            key = winreg.OpenKey(root_key, subkey_path, 0, access_flag)
        except Exception:
            return
        try:
            count, _, _ = winreg.QueryInfoKey(key)
        except Exception:
            return
        for index in range(count):
            try:
                sub_name = winreg.EnumKey(key, index)
            except Exception:
                continue
            try:
                sub_key = winreg.OpenKey(root_key, subkey_path + "\\" + sub_name, 0, access_flag)
            except Exception:
                continue
            try:
                display_name, _ = winreg.QueryValueEx(sub_key, "DisplayName")
            except Exception:
                continue
            if not isinstance(display_name, str):
                continue
            if "pearai" not in display_name.lower():
                continue
            install_location = None
            display_icon = None
            try:
                install_location, _ = winreg.QueryValueEx(sub_key, "InstallLocation")
            except Exception:
                pass
            try:
                display_icon, _ = winreg.QueryValueEx(sub_key, "DisplayIcon")
            except Exception:
                pass

            if display_icon:
                try:
                    icon_path = str(display_icon).split(",")[0].strip().strip('"')
                    icon_candidate = Path(icon_path)
                    if icon_candidate.exists():
                        return str(icon_candidate)
                except Exception:
                    pass
            if install_location:
                candidate = _find_executable_in_directory(Path(str(install_location)))
                if candidate:
                    return candidate

    for root_key, access_flag in hives:
        result = iter_subkeys(root_key, access_flag)
        if result:
            return result
    return None


def _prompt_user_for_pearai_path() -> Optional[str]:
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
        import webbrowser
    except Exception:
        return None

    selected_executable: dict[str, Optional[str]] = {"path": None}

    def on_browse() -> None:
        directory = filedialog.askdirectory(title=translate(
            "CodeIntegrationMessages",
            "Выберите папку установки PearAI",
        ))
        if directory:
            path_var.set(directory)

    def on_open_download() -> None:
        try:
            webbrowser.open(PEARAI_DOWNLOAD_URL)
        except Exception:
            messagebox.showerror(
                translate("CodeIntegrationMessages", "Ошибка"),
                translate("CodeIntegrationMessages", "Не удалось открыть страницу загрузки PearAI."),
            )

    def on_ok() -> None:
        raw_path = path_var.get().strip()
        if not raw_path:
            messagebox.showerror(translate("CodeIntegrationMessages", "Ошибка"), translate(
                "CodeIntegrationMessages",
                "Укажите папку установки PearAI.",
            ))
            return
        base = Path(raw_path)
        if base.is_file():
            if base.exists():
                selected_executable["path"] = str(base)
                root.destroy()
                return
        candidate = _find_executable_in_directory(base)
        if not candidate:
            messagebox.showerror(
                translate("CodeIntegrationMessages", "Ошибка"),
                translate(
                    "CodeIntegrationMessages",
                    "В указанной папке не найден исполняемый файл PearAI.exe.",
                ),
            )
            return
        selected_executable["path"] = candidate
        root.destroy()

    def on_cancel() -> None:
        root.destroy()

    root = tk.Tk()
    root.title(translate("CodeIntegrationMessages", "Настройка PearAI"))
    root.geometry("520x150")
    root.resizable(False, False)
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    main_frame = ttk.Frame(root, padding=10)
    main_frame.pack(fill=tk.BOTH, expand=True)

    description = ttk.Label(
        main_frame,
        text=translate(
            "CodeIntegrationMessages",
            "Не удалось найти PearAI. Укажите папку установки или скачайте приложение.",
        ),
        wraplength=500,
        justify="left",
    )
    description.pack(anchor="w", pady=(0, 8))

    path_row = ttk.Frame(main_frame)
    path_row.pack(fill=tk.X, pady=(0, 8))

    ttk.Label(path_row, text=translate("CodeIntegrationMessages", "Папка PearAI:")).pack(side="left")

    path_var = tk.StringVar()
    path_entry = ttk.Entry(path_row, textvariable=path_var)
    path_entry.pack(side="left", fill=tk.X, expand=True, padx=(5, 5))

    browse_button = ttk.Button(path_row, text=translate("CodeIntegrationMessages", "Обзор..."), command=on_browse)
    browse_button.pack(side="left")

    buttons_row = ttk.Frame(main_frame)
    buttons_row.pack(fill=tk.X)

    download_button = ttk.Button(
        buttons_row,
        text=translate("CodeIntegrationMessages", "Открыть страницу загрузки PearAI"),
        command=on_open_download,
    )
    download_button.pack(side="left")

    buttons_right = ttk.Frame(buttons_row)
    buttons_right.pack(side="right")

    ok_button = ttk.Button(buttons_right, text="OK", command=on_ok)
    ok_button.pack(side="left", padx=(0, 5))

    cancel_button = ttk.Button(buttons_right, text=translate("CodeIntegrationMessages", "Отмена"), command=on_cancel)
    cancel_button.pack(side="left")

    root.mainloop()
    return selected_executable["path"]


def _resolve_executable_with_source(
    explicit_path: Optional[str],
) -> tuple[Optional[str], str]:
    if explicit_path:
        try:
            candidate = Path(explicit_path)
            if candidate.exists():
                return str(candidate), "explicit_path"
        except Exception:
            pass
    env_path = os.getenv("PEARAI_EXECUTABLE") or os.getenv("PEARAI_PATH")
    if env_path:
        try:
            candidate = Path(env_path)
            if candidate.exists():
                return str(candidate), "env"
        except Exception:
            pass
    if sys.platform == "win32":
        registry_candidate = _find_pearai_in_installed_programs()
        if registry_candidate:
            return registry_candidate, "registry"
        try:
            local_appdata = os.getenv("LOCALAPPDATA") or ""
            program_files = os.getenv("PROGRAMFILES") or ""
            program_files_x86 = os.getenv("PROGRAMFILES(X86)") or ""
            for base in (local_appdata, program_files, program_files_x86):
                if not base:
                    continue
                candidate = _find_executable_in_directory(
                    Path(base) / "Programs" / "PearAI"
                )
                if candidate:
                    return candidate, "default_location"
                candidate = _find_executable_in_directory(Path(base) / "PearAI")
                if candidate:
                    return candidate, "default_location"
        except Exception:
            pass
    for name in ("pearai", "PearAI", "pearai.exe", "PearAI.exe"):
        found = shutil.which(name)
        if found:
            return found, f"which:{name}"
    return None, "not_found"


def _resolve_executable(explicit_path: Optional[str]) -> Optional[str]:
    resolved, _source = _resolve_executable_with_source(explicit_path)
    return resolved


def map_language_to_pearai_locale(language_code: Optional[str]) -> Optional[str]:
    if not language_code:
        return None
    normalized = language_code.strip()
    if not normalized:
        return None
    mapping = {
        "ru_RU": "ru",
        "en_US": "en",
        "en_GB": "en",
        "pt_BR": "pt-br",
        "zh_CN": "zh-cn",
        "ja_JP": "ja",
        "ko_KR": "ko",
        "it_IT": "it",
    }
    if normalized in mapping:
        return mapping[normalized]
    lowered = normalized.lower().replace("_", "-")
    if lowered.startswith("zh-"):
        return "zh-cn"
    parts = lowered.split("-")
    if parts:
        return parts[0]
    return lowered


def _ensure_workspace_trust_settings(workspace: Optional[Path]) -> None:
    # Trust is owned by the IDE and the user. Screph must not weaken it.
    del workspace


def _get_screph_bridge_source_dir() -> Optional[Path]:
    candidates: list[Path] = []
    env_dir = os.getenv("SCREPH_PEARAI_BRIDGE_DIR")
    if env_dir:
        try:
            candidates.append(Path(env_dir))
        except Exception:
            pass
    try:
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidates.append(
                parent / "ide_interaction" / "pearai" / "screph_bridge_extension"
            )
    except Exception:
        pass
    runtime_bases = (
        Path(sys.argv[0]).resolve().parent,
        Path(sys.executable).resolve().parent,
    )
    for base in runtime_bases:
        try:
            candidates.append(
                base / "ide_interaction" / "pearai" / "screph_bridge_extension"
            )
        except Exception:
            pass
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return candidate
        except Exception:
            continue
    return None


def _get_pearai_extensions_dir() -> Optional[Path]:
    try:
        home = Path.home()
    except Exception:
        return None
    base = home / ".pearai"
    return base / "extensions"


def _read_extension_manifest(path: Path) -> Optional[dict]:
    try:
        raw = path.read_text(encoding="utf-8")
    except Exception:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return data


def _get_bridge_install_consent(settings_manager: Any) -> bool:
    stored = load_bridge_extension_consent(
        settings_manager,
        PEARAI_NAMESPACE,
        context="PearAI.bridge_consent",
    )
    logger.info("PearAI Bridge consent stored=%s", stored)
    if stored == CONSENT_ACCEPTED:
        return True
    if stored == CONSENT_DECLINED:
        return False
    try:
        from ide_interaction.pearai.pearai_extension_dialog import (
            ask_pearai_bridge_consent,
        )
    except Exception:
        logger.warning("The consent dialog is unavailable, installation of PearAI Bridge skipped")
        return False
    choice = ask_pearai_bridge_consent()
    logger.info("PearAI Bridge consent dialog result=%s", choice)
    if choice is None:
        return False
    save_bridge_extension_consent(
        settings_manager,
        PEARAI_NAMESPACE,
        bool(choice),
        context="PearAI.bridge_consent",
    )
    return choice


def _ensure_screph_bridge_installed(
    settings_manager: Any = None,
) -> bool:
    source_dir = _get_screph_bridge_source_dir()
    if source_dir is None:
        logger.warning("PearAI Bridge source dir not found")
        return False
    if not _get_bridge_install_consent(settings_manager):
        logger.info("PearAI Bridge consent declined")
        return False
    manifest = _read_extension_manifest(source_dir / "package.json")
    if not manifest:
        logger.warning("PearAI Bridge package.json missing or invalid")
        return False
    name = str(manifest.get("name") or "").strip()
    publisher = str(manifest.get("publisher") or "").strip()
    version = str(manifest.get("version") or "").strip()
    if not name or not publisher or not version:
        logger.warning("PearAI Bridge manifest missing fields")
        return False
    built_entry = source_dir / "out" / "extension.js"
    if not built_entry.exists():
        logger.warning("PearAI Bridge build missing: %s", built_entry)
        return False
    extensions_dir = _get_pearai_extensions_dir()
    if extensions_dir is None:
        logger.warning("PearAI extensions dir not found")
        return False
    target_name = f"{publisher}.{name}-{version}"
    target_dir = extensions_dir / target_name
    try:
        extensions_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.exception("Failed to prepare PearAI extensions dir")
        return False
    stale_prefix = f"{publisher}.{name}-"
    try:
        for candidate in extensions_dir.iterdir():
            if not candidate.is_dir():
                continue
            if candidate.name.startswith(stale_prefix) and candidate != target_dir:
                shutil.rmtree(candidate, ignore_errors=True)
                logger.info("Removed stale PearAI Bridge version: %s", candidate)
    except Exception:
        logger.exception("Failed to cleanup stale PearAI Bridge versions")
    if target_dir.is_dir() and not (target_dir / "out" / "extension.js").exists():
        try:
            shutil.rmtree(target_dir, ignore_errors=True)
        except Exception:
            logger.exception("Failed to remove broken PearAI Bridge install")
            return False
    try:
        shutil.copytree(source_dir, target_dir, dirs_exist_ok=True)
        obsolete_path = extensions_dir / ".obsolete"
        try:
            if obsolete_path.exists():
                raw = obsolete_path.read_text(encoding="utf-8")
                data = json.loads(raw) if raw.strip() else {}
                if isinstance(data, dict) and data.pop(target_name, None) is not None:
                    obsolete_path.write_text(
                        json.dumps(data, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    logger.info(
                        "Removed PearAI Bridge from obsolete list: %s", target_name
                    )
        except Exception:
            logger.exception("Failed to cleanup PearAI Bridge obsolete marker")
        logger.info("PearAI Bridge synced: %s", target_dir)
        return True
    except Exception:
        logger.exception("Failed to install PearAI Bridge")
        return False


class PearAILauncher:
    def __init__(self, config: Optional[PearAIConfig] = None) -> None:
        self.config = config or PearAIConfig()

    def launch(
        self,
        workspace: Path,
        extra_args: Optional[Iterable[str]] = None,
        locale: Optional[str] = None,
    ) -> subprocess.Popen:
        workspace = Path(workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        _ensure_workspace_trust_settings(workspace)
        executable, source = _resolve_executable_with_source(self.config.executable_path)
        if not executable:
            logger.warning("PearAI executable not found (source=%s)", source)
            executable = _prompt_user_for_pearai_path()
        if not executable:
            raise FileNotFoundError("PearAI executable not found")
        logger.info("PearAI executable resolved: %s (source=%s)", executable, source)
        args = [executable, "--new-window", str(workspace)]
        effective_locale = locale or self.config.locale
        if effective_locale:
            args.append(f"--locale={effective_locale}")
        if self.config.extra_args:
            args.extend(_sanitize_pearai_extra_args(self.config.extra_args))
        if extra_args:
            args.extend(_sanitize_pearai_extra_args(extra_args))
        logger.info("Launching PearAI: %s", " ".join(args))
        process = subprocess.Popen(args, cwd=str(workspace))
        try:
            if process.poll() is not None:
                logger.error(
                    "PearAI exited immediately (pid=%s, code=%s)",
                    process.pid,
                    process.returncode,
                )
        except Exception:
            logger.exception("Failed to probe PearAI process state")
        return process


class PearAIInteraction(CodeInteractionBase):
    mode = "pearai"
    display_name = "PearAI"

    def is_enabled(self) -> bool:
        return True

    def open(self, workspace: Optional[Path] = None) -> bool:
        try:
            launcher_settings = load_pearai_launcher_settings(
                self.settings_manager,
                context="PearAIInteraction.open",
                raise_on_error=True,
            )
            target_workspace = workspace
            if target_workspace is None:
                target_workspace = launcher_settings.workspace
            target_workspace = Path(target_workspace)
            logger.info("Launching PearAI: workspace=%s", target_workspace)
            if not hasattr(self, "_process"):
                self._process = None
            if not hasattr(self, "_active_workspace"):
                self._active_workspace = None
            if self._process is not None:
                try:
                    if self._process.poll() is None:
                        if self._active_workspace is not None and _same_path(
                            self._active_workspace,
                            target_workspace,
                        ):
                            return True
                        logger.info(
                            "The current PearAI process is open for another workspace; "
                            "a separate window will be created. active_workspace=%s "
                            "target_workspace=%s",
                            self._active_workspace,
                            target_workspace,
                        )
                except Exception:
                    logger.exception("Failed to check the state of the PearAI process")
            bridge_ready = _ensure_screph_bridge_installed(self.settings_manager)
            logger.info("PearAI Bridge install result=%s", bridge_ready)
            launcher = PearAILauncher(
                PearAIConfig(
                    executable_path=launcher_settings.executable_path,
                    extra_args=launcher_settings.extra_args,
                )
            )
            self._process = launcher.launch(target_workspace)
            self._active_workspace = target_workspace
            return True
        except Exception:
            logger.exception("Failed to open PearAI")
            return False

    def _resolve_request_workspace(self, workspace: Optional[Path]) -> Optional[Path]:
        if workspace is not None:
            return Path(workspace)
        configured_workspace = load_launcher_workspace(
            getattr(self, "settings_manager", None),
            PEARAI_NAMESPACE,
            context="PearAIInteraction.request_workspaces",
        )
        if configured_workspace is not None:
            return configured_workspace
        active_workspace = getattr(self, "_active_workspace", None)
        if active_workspace is not None:
            logger.warning(
                "The PearAI request uses active_workspace only because "
                "no explicit/configured workspace is set: %s",
                active_workspace,
            )
            return Path(active_workspace)
        return None

    def _ensure_pearai_window_for_request(
        self,
        target_workspace: Path,
        *,
        operation: str,
    ) -> bool:
        if self.open(target_workspace):
            return True
        logger.error(
            "PearAI request not written: failed to open the PearAI window for "
            "workspace=%s operation=%s",
            target_workspace,
            operation,
        )
        return False

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *, project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        try:
            if project_json_path is None:
                logger.error("PearAI context requires a canonical project JSON")
                return None
            target_workspace = self._resolve_request_workspace(workspace)
            if target_workspace is None:
                logger.error("No workspace found for sending the context to PearAI")
                return None
            if not self._ensure_pearai_window_for_request(
                target_workspace,
                operation="project_context",
            ):
                return None
            from ide_interaction.pearai.pearai_protocol import (
                build_pearai_context_message,
                write_pearai_chat_request,
            )
            from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
            from ide_interaction.agent_handoff_v2.receipts import (
                export_delivery_receipt,
            )

            preparation = prepare_agent_handoff(
                project_file_policy=project_file_policy,
                workspace=target_workspace,
                canonical_project_path=project_json_path,
                guide_paths=(() if guide_path is None else (guide_path,)),
                adapter_profile_id="pearai_manual",
                objective=(
                    "Изучи переданные файлы проекта и используй его "
                    "в следующей задаче."
                ),
                settings_manager=getattr(self, "settings_manager", None),
                required_to_prepare=(),
            )
            simplified_documents = (
                preparation.projection_strategy_id == "simplified_documents"
            )
            context_message = build_pearai_context_message(
                project_json=(
                    None
                    if simplified_documents
                    else preparation.bundle.canonical_path
                ),
                guide_path=(
                    None
                    if simplified_documents
                    else (
                        preparation.bundle.authoring_guide_paths[0]
                        if preparation.bundle.authoring_guide_paths
                        else None
                    )
                ),
            )
            if not context_message and not simplified_documents:
                logger.error(
                    "The PearAI context is empty: workspace=%s project_json=%s guide=%s",
                    workspace,
                    project_json_path,
                    guide_path,
                )
                return None
            message = preparation.composer_message
            if context_message:
                message += "\n\nAttached content preview:\n" + context_message
            store = preparation.control_store
            claimed = store.claim_delivery(
                preparation.intent.delivery.delivery_id,
                lease_owner="pearai_manual",
            )
            try:
                request_path = write_pearai_chat_request(
                    workspace=target_workspace,
                    message=message,
                    project_json=(
                        None
                        if simplified_documents
                        else preparation.bundle.canonical_path
                    ),
                    guide_path=(
                        None
                        if simplified_documents
                        else (
                            preparation.bundle.authoring_guide_paths[0]
                            if preparation.bundle.authoring_guide_paths
                            else None
                        )
                    ),
                    attachments=preparation.bundle.attachment_paths,
                    handoff={
                        "schema": "screph.agent_handoff.v2",
                        "schema_version": "2.0.0",
                        "task": preparation.intent.task.to_dict(),
                        "transport": dict(preparation.bundle.transport),
                        "transport_path": str(
                            preparation.bundle.transport_path
                        ),
                    },
                )
                store.add_evidence(
                    claimed=claimed,
                    kind="transport_accepted",
                    producer="pearai_manual",
                    strength="transport",
                    summary={"request_path": str(request_path)},
                )
                store.complete_attempt(
                    claimed,
                    delivery_state="adapter_accepted",
                )
                export_delivery_receipt(
                    store,
                    preparation.intent.delivery.delivery_id,
                )
                return request_path
            except Exception as exc:
                store.fail_attempt(
                    claimed,
                    error_code="adapter_unavailable",
                    error_message=str(exc),
                    retryable=False,
                )
                raise
        except Exception:
            logger.exception("Failed to send the context to PearAI")
            return None

    def send_generation_request(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *,
        delivery_resources: Iterable[Any] = (),
        objective: str | None = None,
        auto_generate: bool = True,
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        try:
            if project_json_path is None:
                logger.error("PearAI generation requires a canonical project JSON")
                return None
            target_workspace = self._resolve_request_workspace(workspace)
            if target_workspace is None:
                logger.error("No workspace found for sending generate_code to PearAI")
                return None
            if not self._ensure_pearai_window_for_request(
                target_workspace,
                operation="generate_code",
            ):
                return None
            from ide_interaction.pearai.pearai_protocol import (
                build_pearai_context_message,
                write_pearai_chat_request,
            )
            from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
            from ide_interaction.agent_handoff_v2.receipts import (
                export_delivery_receipt,
            )

            preparation = prepare_agent_handoff(
                workspace=target_workspace,
                canonical_project_path=project_json_path,
                guide_paths=(() if guide_path is None else (guide_path,)),
                adapter_profile_id="pearai_manual",
                objective=(str(objective or "").strip() or (
                    "Сгенерируй или обнови рабочий код автоматизации и сообщи "
                    "об изменённых файлах и выполненной проверке."
                )),
                settings_manager=getattr(self, "settings_manager", None),
                required_to_prepare=(),
                delivery_resources=tuple(delivery_resources),
                project_file_policy=project_file_policy,
            )
            simplified_documents = (
                preparation.projection_strategy_id == "simplified_documents"
            )
            context_message = build_pearai_context_message(
                project_json=(
                    None
                    if simplified_documents
                    else preparation.bundle.canonical_path
                ),
                guide_path=(
                    None
                    if simplified_documents
                    else (
                        preparation.bundle.authoring_guide_paths[0]
                        if preparation.bundle.authoring_guide_paths
                        else None
                    )
                ),
            )
            base_message = preparation.composer_message
            message = base_message if not context_message else base_message + "\n\n" + context_message
            store = preparation.control_store
            claimed = store.claim_delivery(
                preparation.intent.delivery.delivery_id,
                lease_owner="pearai_manual",
            )
            try:
                request_path = write_pearai_chat_request(
                    workspace=target_workspace,
                    message=message,
                    project_json=(
                        None
                        if simplified_documents
                        else preparation.bundle.canonical_path
                    ),
                    guide_path=(
                        None
                        if simplified_documents
                        else (
                            preparation.bundle.authoring_guide_paths[0]
                            if preparation.bundle.authoring_guide_paths
                            else None
                        )
                    ),
                    kind="generate_code",
                    attachments=preparation.bundle.attachment_paths,
                    handoff={
                        "schema": "screph.agent_handoff.v2",
                        "schema_version": "2.0.0",
                        "task": preparation.intent.task.to_dict(),
                        "transport": dict(preparation.bundle.transport),
                        "transport_path": str(
                            preparation.bundle.transport_path
                        ),
                    },
                )
                store.add_evidence(
                    claimed=claimed,
                    kind="transport_accepted",
                    producer="pearai_manual",
                    strength="transport",
                    summary={"request_path": str(request_path)},
                )
                store.complete_attempt(
                    claimed,
                    delivery_state="adapter_accepted",
                )
                export_delivery_receipt(
                    store,
                    preparation.intent.delivery.delivery_id,
                )
                return request_path
            except Exception as exc:
                store.fail_attempt(
                    claimed,
                    error_code="adapter_unavailable",
                    error_message=str(exc),
                    retryable=False,
                )
                raise
        except Exception:
            logger.exception("Failed to send the generation request to PearAI")
            return None

    def send_selection_request_v2(
        self,
        *,
        workspace: Path,
        project_json_path: Path,
        task_context: dict[str, Any],
        delivery_resources: Iterable[Any] = (),
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        """Queue one typed staged-selection task through the Pear bridge."""

        try:
            target_workspace = Path(workspace)
            if not self._ensure_pearai_window_for_request(
                target_workspace,
                operation="selection_context_v2",
            ):
                return None
            from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
            from ide_interaction.agent_handoff_v2.receipts import (
                export_delivery_receipt,
            )
            from ide_interaction.pearai.pearai_protocol import (
                write_pearai_chat_request,
            )

            preparation = prepare_agent_handoff(
                workspace=target_workspace,
                canonical_project_path=project_json_path,
                guide_paths=None,
                adapter_profile_id="pearai_manual",
                objective=(
                    "Используй task_context как staged-выделение Screph и "
                    "обнови реализацию, не считая выделение canonical-данными."
                ),
                settings_manager=getattr(self, "settings_manager", None),
                task_context=task_context,
                delivery_resources=tuple(delivery_resources),
                project_file_policy=project_file_policy,
            )
            store = preparation.control_store
            claimed = store.claim_delivery(
                preparation.intent.delivery.delivery_id,
                lease_owner="pearai_manual:selection",
            )
            try:
                request_path = write_pearai_chat_request(
                    workspace=target_workspace,
                    message=preparation.composer_message,
                    project_json=None,
                    guide_path=None,
                    kind="selection_context_v2",
                    attachments=preparation.bundle.attachment_paths,
                    handoff={
                        "schema": "screph.agent_handoff.v2",
                        "schema_version": "2.0.0",
                        "task": preparation.intent.task.to_dict(),
                        "transport": dict(preparation.bundle.transport),
                        "transport_path": str(
                            preparation.bundle.transport_path
                        ),
                    },
                )
                store.add_evidence(
                    claimed=claimed,
                    kind="transport_accepted",
                    producer="pearai_manual",
                    strength="transport",
                    summary={"request_path": str(request_path)},
                )
                store.complete_attempt(
                    claimed,
                    delivery_state="adapter_accepted",
                )
                export_delivery_receipt(
                    store,
                    preparation.intent.delivery.delivery_id,
                )
                return request_path
            except Exception as exc:
                store.fail_attempt(
                    claimed,
                    error_code="adapter_unavailable",
                    error_message=str(exc),
                    retryable=False,
                )
                raise
        except Exception:
            logger.exception("Failed to send the selection task to PearAI")
            return None
