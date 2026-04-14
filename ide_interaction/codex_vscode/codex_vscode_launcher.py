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


VSCODE_DOWNLOAD_URL = "https://code.visualstudio.com/"

logger = logging.getLogger(__name__)


@dataclass
class CodexVSCodeConfig:
    executable_path: Optional[str] = None
    extra_args: tuple[str, ...] = ()


def _find_executable_in_directory(base: Path) -> Optional[str]:
    try:
        base = Path(base)
    except Exception:
        return None
    candidates = [
        base / "Code.exe",
        base / "Code - Insiders.exe",
        base / "bin" / "code.cmd",
        base / "bin" / "code-insiders.cmd",
        base / "code.cmd",
        base / "code-insiders.cmd",
        base / "bin" / "code",
        base / "bin" / "code-insiders",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def _prompt_user_for_vscode_path() -> Optional[str]:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
        import webbrowser
    except Exception:
        return None

    selected_executable: dict[str, Optional[str]] = {"path": None}

    def on_browse() -> None:
        file_path = filedialog.askopenfilename(
            title="Выберите исполняемый файл VS Code",
            filetypes=[
                ("Executable Files", "*.exe"),
                ("Command Files", "*.cmd"),
                ("All Files", "*.*"),
            ],
        )
        if file_path:
            path_var.set(file_path)

    def on_open_download() -> None:
        try:
            webbrowser.open(VSCODE_DOWNLOAD_URL)
        except Exception:
            messagebox.showerror(
                "Ошибка",
                "Не удалось открыть страницу загрузки Visual Studio Code.",
            )

    def on_ok() -> None:
        raw_path = path_var.get().strip()
        if not raw_path:
            messagebox.showerror(
                "Ошибка", "Укажите путь к Code.exe или code.cmd."
            )
            return
        candidate = Path(raw_path)
        if candidate.is_dir():
            resolved = _find_executable_in_directory(candidate)
            if not resolved:
                messagebox.showerror(
                    "Ошибка",
                    "В указанной папке не найден исполняемый файл Visual Studio Code.",
                )
                return
            selected_executable["path"] = resolved
        elif candidate.exists():
            selected_executable["path"] = str(candidate)
        else:
            messagebox.showerror("Ошибка", "Указанный путь не существует.")
            return
        root.destroy()

    def on_cancel() -> None:
        root.destroy()

    root = tk.Tk()
    root.title("Настройка Codex VS Code")
    root.geometry("560x160")
    root.resizable(False, False)
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    main_frame = ttk.Frame(root, padding=10)
    main_frame.pack(fill=tk.BOTH, expand=True)

    description = ttk.Label(
        main_frame,
        text=(
            "Screph не нашел Visual Studio Code. "
            "Укажите путь к Code.exe/code.cmd или откройте страницу загрузки."
        ),
        wraplength=530,
        justify="left",
    )
    description.pack(anchor="w", pady=(0, 8))

    path_row = ttk.Frame(main_frame)
    path_row.pack(fill=tk.X, pady=(0, 8))
    ttk.Label(path_row, text="VS Code:").pack(side="left")

    path_var = tk.StringVar()
    path_entry = ttk.Entry(path_row, textvariable=path_var)
    path_entry.pack(side="left", fill=tk.X, expand=True, padx=(5, 5))

    browse_button = ttk.Button(path_row, text="Обзор...", command=on_browse)
    browse_button.pack(side="left")

    buttons_row = ttk.Frame(main_frame)
    buttons_row.pack(fill=tk.X)

    download_button = ttk.Button(
        buttons_row,
        text="Открыть страницу загрузки VS Code",
        command=on_open_download,
    )
    download_button.pack(side="left")

    buttons_right = ttk.Frame(buttons_row)
    buttons_right.pack(side="right")
    ttk.Button(buttons_right, text="OK", command=on_ok).pack(side="left", padx=(0, 5))
    ttk.Button(buttons_right, text="Отмена", command=on_cancel).pack(side="left")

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
    env_path = (
        os.getenv("SCREPH_CODEX_VSCODE_EXECUTABLE")
        or os.getenv("VSCODE_EXECUTABLE")
        or os.getenv("SCREPH_VSCODE_EXECUTABLE")
    )
    if env_path:
        try:
            candidate = Path(env_path)
            if candidate.exists():
                return str(candidate), "env"
        except Exception:
            pass
    if sys.platform == "win32":
        common_paths: list[Path] = []
        for raw_base in (
            os.getenv("LOCALAPPDATA"),
            os.getenv("PROGRAMFILES"),
            os.getenv("PROGRAMFILES(X86)"),
        ):
            if not raw_base:
                continue
            base = Path(raw_base)
            common_paths.extend(
                [
                    base / "Programs" / "Microsoft VS Code",
                    base / "Programs" / "Microsoft VS Code Insiders",
                    base / "Microsoft VS Code",
                    base / "Microsoft VS Code Insiders",
                ]
            )
        for base in common_paths:
            candidate = _find_executable_in_directory(base)
            if candidate:
                return candidate, "default_location"
    for name in (
        "code",
        "code-insiders",
        "code.cmd",
        "code-insiders.cmd",
        "Code.exe",
        "Code - Insiders.exe",
    ):
        found = shutil.which(name)
        if found:
            return found, f"which:{name}"
    return None, "not_found"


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
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def _get_codex_bridge_source_dir() -> Optional[Path]:
    candidates: list[Path] = []
    env_dir = os.getenv("SCREPH_CODEX_VSCODE_BRIDGE_DIR")
    if env_dir:
        try:
            candidates.append(Path(env_dir))
        except Exception:
            pass
    try:
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidates.append(
                parent
                / "ide_interaction"
                / "codex_vscode"
                / "codex_vscode_bridge_extension"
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
                base
                / "ide_interaction"
                / "codex_vscode"
                / "codex_vscode_bridge_extension"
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


def _get_vscode_extensions_dir(executable_path: Optional[str]) -> Optional[Path]:
    env_dir = os.getenv("SCREPH_CODEX_VSCODE_EXTENSIONS_DIR")
    if env_dir:
        try:
            return Path(env_dir)
        except Exception:
            return None
    try:
        home = Path.home()
    except Exception:
        return None
    lowered = str(executable_path or "").lower()
    if "insiders" in lowered:
        return home / ".vscode-insiders" / "extensions"
    return home / ".vscode" / "extensions"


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
    key = "codex_vscode.bridge_extension_consent"
    stored = settings_manager.get_setting(key, None, expected_type=str)
    logger.info("Codex VS Code Bridge consent stored=%s", stored)
    if stored == "accepted":
        return True
    if stored == "declined":
        return False
    try:
        from ide_interaction.codex_vscode.codex_extension_dialog import (
            ask_codex_vscode_bridge_consent,
        )
    except Exception:
        logger.warning(
            "Диалог согласия недоступен, установка Codex VS Code Bridge разрешена"
        )
        settings_manager.set_setting(key, "accepted")
        return True
    choice = ask_codex_vscode_bridge_consent()
    logger.info("Codex VS Code Bridge consent dialog result=%s", choice)
    if choice is None:
        return False
    settings_manager.set_setting(key, "accepted" if choice else "declined")
    return choice


def _ensure_codex_bridge_installed(
    executable_path: Optional[str],
    settings_manager: Optional[SettingsManager] = None,
) -> bool:
    source_dir = _get_codex_bridge_source_dir()
    if source_dir is None:
        logger.warning("Codex VS Code Bridge source dir not found")
        return False
    sm = settings_manager or SettingsManager.instance()
    if not _get_bridge_install_consent(sm):
        logger.info("Codex VS Code Bridge consent declined")
        return False
    manifest = _read_extension_manifest(source_dir / "package.json")
    if not manifest:
        logger.warning("Codex VS Code Bridge package.json missing or invalid")
        return False
    name = str(manifest.get("name") or "").strip()
    publisher = str(manifest.get("publisher") or "").strip()
    version = str(manifest.get("version") or "").strip()
    if not name or not publisher or not version:
        logger.warning("Codex VS Code Bridge manifest missing fields")
        return False
    built_entry = source_dir / "out" / "extension.js"
    if not built_entry.exists():
        logger.warning("Codex VS Code Bridge build missing: %s", built_entry)
        return False
    extensions_dir = _get_vscode_extensions_dir(executable_path)
    if extensions_dir is None:
        logger.warning("VS Code extensions dir not found")
        return False
    target_name = f"{publisher}.{name}-{version}"
    target_dir = extensions_dir / target_name
    try:
        extensions_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.exception("Failed to prepare VS Code extensions dir")
        return False
    stale_prefix = f"{publisher}.{name}-"
    try:
        for candidate in extensions_dir.iterdir():
            if not candidate.is_dir():
                continue
            if candidate.name.startswith(stale_prefix) and candidate != target_dir:
                shutil.rmtree(candidate, ignore_errors=True)
                logger.info("Removed stale Codex VS Code Bridge version: %s", candidate)
    except Exception:
        logger.exception("Failed to cleanup stale Codex VS Code Bridge versions")
    if target_dir.is_dir() and not (target_dir / "out" / "extension.js").exists():
        try:
            shutil.rmtree(target_dir, ignore_errors=True)
        except Exception:
            logger.exception("Failed to remove broken Codex VS Code Bridge install")
            return False
    try:
        shutil.copytree(source_dir, target_dir, dirs_exist_ok=True)
        logger.info("Codex VS Code Bridge synced: %s", target_dir)
        return True
    except Exception:
        logger.exception("Failed to install Codex VS Code Bridge")
        return False


class CodexVSCodeLauncher:
    def __init__(self, config: Optional[CodexVSCodeConfig] = None) -> None:
        self.config = config or CodexVSCodeConfig()

    def launch(
        self,
        workspace: Path,
        extra_args: Optional[Iterable[str]] = None,
    ) -> subprocess.Popen:
        workspace = Path(workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        _ensure_workspace_trust_settings(workspace)
        executable, source = _resolve_executable_with_source(self.config.executable_path)
        if not executable:
            logger.warning("VS Code executable not found (source=%s)", source)
            executable = _prompt_user_for_vscode_path()
        if not executable:
            raise FileNotFoundError("VS Code executable not found")
        logger.info("VS Code executable resolved: %s (source=%s)", executable, source)
        args = [
            executable,
            str(workspace),
            "--reuse-window",
            "--disable-workspace-trust",
        ]
        if self.config.extra_args:
            args.extend(self.config.extra_args)
        if extra_args:
            args.extend(list(extra_args))
        logger.info("Launching VS Code: %s", " ".join(args))
        process = subprocess.Popen(args, cwd=str(workspace))
        try:
            if process.poll() is not None:
                logger.error(
                    "VS Code exited immediately (pid=%s, code=%s)",
                    process.pid,
                    process.returncode,
                )
        except Exception:
            logger.exception("Failed to probe VS Code process state")
        return process


class CodexVSCodeInteraction(CodeInteractionBase):
    mode = "codex_vscode"
    display_name = "Codex VS Code"

    def is_enabled(self) -> bool:
        return True

    def open(self, workspace: Optional[Path] = None) -> bool:
        try:
            sm = self.settings_manager or SettingsManager.instance()
            exec_path = sm.get_setting(
                "codex_vscode.executable_path", "", expected_type=str
            )
            extra_args_raw = sm.get_setting(
                "codex_vscode.extra_args", "", expected_type=str
            )
            extra_args = ()
            if extra_args_raw:
                try:
                    extra_args = tuple(shlex.split(str(extra_args_raw)))
                except Exception:
                    extra_args = tuple(str(extra_args_raw).split())
            target_workspace = workspace
            if target_workspace is None:
                ws_text = sm.get_setting(
                    "codex_vscode.workspace", "", expected_type=str
                )
                target_workspace = Path(ws_text) if ws_text else get_runtime_file(
                    "automation_runtime", "project"
                )
            logger.info("Запуск Codex VS Code: workspace=%s", target_workspace)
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
            bridge_ready = _ensure_codex_bridge_installed(exec_path, sm)
            logger.info("Codex VS Code Bridge install result=%s", bridge_ready)
            launcher = CodexVSCodeLauncher(
                CodexVSCodeConfig(executable_path=exec_path, extra_args=extra_args)
            )
            self._process = launcher.launch(Path(target_workspace))
            self._active_workspace = Path(target_workspace)
            return True
        except Exception:
            logger.exception("Не удалось открыть Codex VS Code")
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
            ws_text = sm.get_setting("codex_vscode.workspace", "", expected_type=str)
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

    def _build_request_attachments(
        self,
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
    ) -> list[Path]:
        attachments: list[Path] = []
        for item in (guide_path, project_json_path):
            if item is None:
                continue
            attachments.append(Path(item))
        return attachments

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
            from ide_interaction.codex_vscode.codex_protocol import (
                build_codex_context_message,
                write_codex_chat_request,
            )

            attachments = self._build_request_attachments(project_json_path, guide_path)
            context_message = build_codex_context_message(
                project_json=project_json_path,
                guide_path=guide_path,
                attachments=attachments,
            )
            if not context_message:
                return None
            message = (
                "Контекст Screph для Codex в VS Code: изучи guide и project_json, "
                "используй их как основной источник для работы с проектом автоматизации."
                "\n\n"
                + context_message
            )
            primary_path: Optional[Path] = None
            for target_workspace in workspaces:
                request_path = write_codex_chat_request(
                    workspace=target_workspace,
                    message=message,
                    project_json=project_json_path,
                    guide_path=guide_path,
                    attachments=attachments,
                )
                if request_path is not None and primary_path is None:
                    primary_path = request_path
            return primary_path
        except Exception:
            logger.exception("Не удалось отправить контекст в Codex VS Code")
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
            from ide_interaction.codex_vscode.codex_protocol import (
                build_codex_context_message,
                write_codex_chat_request,
            )

            attachments = self._build_request_attachments(project_json_path, guide_path)
            context_message = build_codex_context_message(
                project_json=project_json_path,
                guide_path=guide_path,
                attachments=attachments,
            )
            base_message = (
                "Сгенерируй или обнови код автоматизации Screph в текущем workspace. "
                "Используй прикрепленные guide и project_json, внеси изменения в файлы "
                "проекта и объясни коротко, что было сделано."
            )
            message = (
                base_message
                if not context_message
                else base_message + "\n\n" + context_message
            )
            primary_path: Optional[Path] = None
            for target_workspace in workspaces:
                request_path = write_codex_chat_request(
                    workspace=target_workspace,
                    message=message,
                    project_json=project_json_path,
                    guide_path=guide_path,
                    kind="generate_code",
                    attachments=attachments,
                )
                if request_path is not None and primary_path is None:
                    primary_path = request_path
            return primary_path
        except Exception:
            logger.exception("Не удалось отправить запрос генерации в Codex VS Code")
            return None
