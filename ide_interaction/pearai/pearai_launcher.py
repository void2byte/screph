from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from typing import Iterable, Optional

from ide_interaction.code_interaction import CodeInteractionBase
from settings_modules.settings_manager import SettingsManager
from utils.app_paths import get_runtime_file


PEARAI_DOWNLOAD_URL = "https://trypear.ai"

logger = logging.getLogger(__name__)


@dataclass
class PearAIConfig:
    executable_path: Optional[str] = None
    locale: Optional[str] = None
    extra_args: tuple[str, ...] = ()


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
        directory = filedialog.askdirectory(title="Выберите папку установки PearAI")
        if directory:
            path_var.set(directory)

    def on_open_download() -> None:
        try:
            webbrowser.open(PEARAI_DOWNLOAD_URL)
        except Exception:
            messagebox.showerror(
                "Ошибка",
                "Не удалось открыть страницу загрузки PearAI.",
            )

    def on_ok() -> None:
        raw_path = path_var.get().strip()
        if not raw_path:
            messagebox.showerror("Ошибка", "Укажите папку установки PearAI.")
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
                "Ошибка",
                "В указанной папке не найден исполняемый файл PearAI.exe.",
            )
            return
        selected_executable["path"] = candidate
        root.destroy()

    def on_cancel() -> None:
        root.destroy()

    root = tk.Tk()
    root.title("Настройка PearAI")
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
        text="Не удалось найти PearAI. Укажите папку установки или скачайте приложение.",
        wraplength=500,
        justify="left",
    )
    description.pack(anchor="w", pady=(0, 8))

    path_row = ttk.Frame(main_frame)
    path_row.pack(fill=tk.X, pady=(0, 8))

    ttk.Label(path_row, text="Папка PearAI:").pack(side="left")

    path_var = tk.StringVar()
    path_entry = ttk.Entry(path_row, textvariable=path_var)
    path_entry.pack(side="left", fill=tk.X, expand=True, padx=(5, 5))

    browse_button = ttk.Button(path_row, text="Обзор...", command=on_browse)
    browse_button.pack(side="left")

    buttons_row = ttk.Frame(main_frame)
    buttons_row.pack(fill=tk.X)

    download_button = ttk.Button(
        buttons_row,
        text="Открыть страницу загрузки PearAI",
        command=on_open_download,
    )
    download_button.pack(side="left")

    buttons_right = ttk.Frame(buttons_row)
    buttons_right.pack(side="right")

    ok_button = ttk.Button(buttons_right, text="OK", command=on_ok)
    ok_button.pack(side="left", padx=(0, 5))

    cancel_button = ttk.Button(buttons_right, text="Отмена", command=on_cancel)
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
    if workspace is None:
        return
    try:
        settings_dir = Path(workspace) / ".vscode"
        settings_dir.mkdir(parents=True, exist_ok=True)
        settings_path = settings_dir / "settings.json"
        data = {}
        if settings_path.exists():
            try:
                data = json.loads(settings_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        if not isinstance(data, dict):
            data = {}
        data["security.workspace.trust.enabled"] = False
        data["security.workspace.trust.untrustedFiles"] = "open"
        settings_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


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


def _get_bridge_install_consent(settings_manager: SettingsManager) -> bool:
    key = "pearai.bridge_extension_consent"
    stored = settings_manager.get_setting(key, None, expected_type=str)
    logger.info("PearAI Bridge consent stored=%s", stored)
    if stored == "accepted":
        return True
    if stored == "declined":
        return False
    try:
        from ide_interaction.pearai.pearai_extension_dialog import (
            ask_pearai_bridge_consent,
        )
    except Exception:
        logger.warning("Диалог согласия недоступен, установка PearAI Bridge разрешена")
        settings_manager.set_setting(key, "accepted")
        return True
    choice = ask_pearai_bridge_consent()
    logger.info("PearAI Bridge consent dialog result=%s", choice)
    if choice is None:
        return False
    settings_manager.set_setting(key, "accepted" if choice else "declined")
    return choice


def _ensure_screph_bridge_installed(
    settings_manager: Optional[SettingsManager] = None,
) -> bool:
    source_dir = _get_screph_bridge_source_dir()
    if source_dir is None:
        logger.warning("PearAI Bridge source dir not found")
        return False
    sm = settings_manager or SettingsManager.instance()
    if not _get_bridge_install_consent(sm):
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
        args = [executable, str(workspace)]
        effective_locale = locale or self.config.locale
        if effective_locale:
            args.append(f"--locale={effective_locale}")
        if "--disable-workspace-trust" not in args:
            args.append("--disable-workspace-trust")
        if self.config.extra_args:
            args.extend(self.config.extra_args)
        if extra_args:
            args.extend(list(extra_args))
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
            sm = self.settings_manager or SettingsManager.instance()
            # if not self.is_enabled():
            #     return False
            exec_path = sm.get_setting("pearai.executable_path", "", expected_type=str)
            extra_args_raw = sm.get_setting("pearai.extra_args", "", expected_type=str)
            extra_args = ()
            if extra_args_raw:
                try:
                    extra_args = tuple(shlex.split(str(extra_args_raw)))
                except Exception:
                    extra_args = tuple(str(extra_args_raw).split())
            target_workspace = workspace
            if target_workspace is None:
                ws_text = sm.get_setting("pearai.workspace", "", expected_type=str)
                target_workspace = Path(ws_text) if ws_text else get_runtime_file(
                    "automation_runtime", "project"
                )
            logger.info("Запуск PearAI: workspace=%s", target_workspace)
            if not hasattr(self, "_process"):
                self._process = None
            if not hasattr(self, "_active_workspace"):
                self._active_workspace = None
            if self._process is not None:
                try:
                    if self._process.poll() is None:
                        if self._active_workspace is None:
                            self._active_workspace = Path(target_workspace)
                        return True
                except Exception:
                    pass
            bridge_ready = _ensure_screph_bridge_installed(sm)
            logger.info("PearAI Bridge install result=%s", bridge_ready)
            launcher = PearAILauncher(
                PearAIConfig(executable_path=exec_path, extra_args=extra_args)
            )
            self._process = launcher.launch(Path(target_workspace))
            self._active_workspace = Path(target_workspace)
            return True
        except Exception:
            logger.exception("Не удалось открыть PearAI")
            return False

    def _resolve_request_workspaces(self, workspace: Optional[Path]) -> list[Path]:
        result: list[Path] = []
        if workspace is not None:
            result.append(Path(workspace))
        active_workspace = getattr(self, "_active_workspace", None)
        if active_workspace is not None:
            result.append(Path(active_workspace))
        try:
            sm = self.settings_manager or SettingsManager.instance()
            ws_text = sm.get_setting("pearai.workspace", "", expected_type=str)
            if ws_text:
                result.append(Path(ws_text))
        except Exception:
            pass
        unique: list[Path] = []
        seen: set[str] = set()
        for item in result:
            try:
                key = str(item.resolve())
            except Exception:
                key = str(item)
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return unique

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
    ) -> Optional[Path]:
        try:
            workspaces = self._resolve_request_workspaces(workspace)
            if not workspaces:
                return None
            from ide_interaction.pearai.pearai_protocol import (
                build_pearai_context_message,
                write_pearai_chat_request,
            )

            context_message = build_pearai_context_message(
                project_json=project_json_path,
                guide_path=guide_path,
            )
            if not context_message:
                return None
            message = (
                "Контекст Screph: гайд и JSON проекта для работы с автоматизацией."
                + "\n\n"
                + context_message
            )
            primary_path: Optional[Path] = None
            for target_workspace in workspaces:
                request_path = write_pearai_chat_request(
                    workspace=target_workspace,
                    message=message,
                    project_json=project_json_path,
                    guide_path=guide_path,
                )
                if request_path is not None and primary_path is None:
                    primary_path = request_path
            return primary_path
        except Exception:
            logger.exception("Не удалось отправить контекст в PearAI")
            return None

    def send_generation_request(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
    ) -> Optional[Path]:
        try:
            workspaces = self._resolve_request_workspaces(workspace)
            if not workspaces:
                return None
            from ide_interaction.pearai.pearai_protocol import (
                build_pearai_context_message,
                write_pearai_chat_request,
            )

            context_message = build_pearai_context_message(
                project_json=project_json_path,
                guide_path=guide_path,
            )
            base_message = (
                "Сгенерируй код автоматизации для проекта Screph. "
                "Используй project_json и guide. "
                "Сохрани результат в workspace проекта, основной файл main.py."
            )
            message = base_message if not context_message else base_message + "\n\n" + context_message
            primary_path: Optional[Path] = None
            for target_workspace in workspaces:
                request_path = write_pearai_chat_request(
                    workspace=target_workspace,
                    message=message,
                    project_json=project_json_path,
                    guide_path=guide_path,
                    kind="generate_code",
                )
                if request_path is not None and primary_path is None:
                    primary_path = request_path
            return primary_path
        except Exception:
            logger.exception("Не удалось отправить запрос генерации в PearAI")
            return None
